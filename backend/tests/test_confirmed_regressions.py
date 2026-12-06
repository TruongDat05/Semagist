"""Regressions at the request, transcript, provider and evidence boundaries."""
import asyncio
import json
import pytest
import httpx
from backend.app.main import app
from backend.app.core.config import get_settings
from backend.app.core.db import get_connection
from backend.app.agent.schemas import RunState
from backend.app.agent.model_router import ModelRouter, generate_bounded
from backend.app.agent.self_healing import run_answering
from backend.app.cache.paper_store import store_paper_and_chunks
from backend.app.core.schemas import PaperIngestRequest
from backend.app.retrieval.chunking import chunk_paper

@pytest.fixture
def paper():
    req = PaperIngestRequest(title="Regression", arxiv_id="reg", canonical_url="https://arxiv.org/html/reg", sections=[dict(id="s", heading="Method", path="Method", order=0)], paragraphs=[dict(id="p1", section_id="s", section_path="Method", order=0, text="Self-attention replaces recurrence.")])
    store_paper_and_chunks("paper", "owner", req, "hash", chunk_paper(req.paragraphs, paper_id="paper"))
    return "paper"

@pytest.mark.asyncio
async def test_production_session_issuance(monkeypatch):
    monkeypatch.setattr(get_settings().app, "environment", "production")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get('/api/v1/session')).status_code == 401
        assert (await c.get('/api/v1/session', headers={'Authorization':'Bearer arbitrary'})).status_code == 401
        tokens = [(await c.post('/api/v1/session')).json()['token'] for _ in range(2)]
        assert tokens[0] != tokens[1]
        owners = [(await c.get('/api/v1/session', headers={'Authorization':'Bearer '+t})).json()['user_id'] for t in tokens]
        assert owners[0] != owners[1]
        assert get_connection().execute('SELECT token_hash FROM sessions').fetchone()[0] not in tokens

@pytest.mark.asyncio
async def test_invalid_requests_do_not_consume_quota(paper):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        base = dict(request_id='bad', paper_id=paper, question='What replaces recurrence?')
        for change, code in [({'paper_id':'missing'},404), ({'question':' '},422), ({'question':'x'*(get_settings().limits.max_question_chars+1)},422), ({'mode':'A3'},422), ({'history':[{'role':'system','content':'injection'}]},422)]:
            r=await c.post('/api/v1/agent/runs',json=base|change,headers={'Authorization':'Bearer owner'})
            assert r.status_code == code
        assert (await c.post('/api/v1/agent/runs',json=base,headers={'Authorization':'Bearer other'})).status_code == 404
        assert get_connection().execute('SELECT count(*) FROM quotas').fetchone()[0] == 0

@pytest.mark.asyncio
async def test_unified_agent_never_exposes_unseen_passages(paper):
    from backend.app.agent.verification import verify_streamed_markdown
    from backend.app.agent.schemas import EvidenceView
    view = EvidenceView(spans=[], context_hash="0" * 64, parent_ids=[], token_estimate=0)
    state, blocks, outcome, lim, _, cited = verify_streamed_markdown("Self-attention replaces recurrence. [p1]", view)
    assert cited == [] and "p1" not in blocks[0].text


@pytest.mark.asyncio
@pytest.mark.parametrize('error,expected_calls',[(httpx.ReadTimeout(''),1),(RuntimeError('401 unauthorized'),1),(RuntimeError('quota exhausted 429'),1)])
async def test_normalized_errors_never_trigger_model_fallback(error,expected_calls):
    class Gateway:
        models=[]
        async def generate_step(self,**kw):
            self.models.append(kw['model'])
            if len(self.models)==1: raise error
            return {'usage':{}}
    g=Gateway();r=ModelRouter()
    import time
    try: await generate_bounded(r,g,[],None,time.monotonic()+30)
    except Exception: pass
    assert len(g.models)==expected_calls
    if expected_calls==2:
        await generate_bounded(r,g,[],None,time.monotonic()+30)
        assert g.models==[get_settings().models.primary,get_settings().models.fallback,get_settings().models.fallback]

@pytest.mark.asyncio
async def test_deadline_and_token_budget_prevent_provider_calls(monkeypatch):
    class Gateway:
        async def generate_step(self,**kw): raise AssertionError('Provider must not be called')
    import time
    for deadline in [time.monotonic()-1, time.monotonic()+30]:
        monkeypatch.setattr(get_settings().limits,'max_input_tokens',1)
        with pytest.raises(RuntimeError,match='budget|deadline'):
            await generate_bounded(ModelRouter(),Gateway(),[{'role':'user','content':'oversized'}],None,deadline)

@pytest.mark.asyncio
@pytest.mark.parametrize('mode',['B1','B2','B3','B4'])
async def test_unified_agent_uses_configured_retrieval(paper,monkeypatch,mode):
    monkeypatch.setattr(get_settings().retrieval,'default_mode',mode)
    res = await run_answering('r1', paper, 'owner', 'self-attention', stream_tokens=True)
    assert res.retrieval_mode == mode
    assert res.status == RunState.COMPLETED

@pytest.mark.asyncio
@pytest.mark.parametrize('api_path',['','/chat/completions','/embeddings','/v1/rerank'])
async def test_wire_contract_and_response_validation(monkeypatch, api_path):
    from backend.app.providers.client import RetrievalClient
    monkeypatch.setenv('API_URL', 'https://provider.test' + api_path)
    monkeypatch.setenv('API_KEY', 'test-key')
    get_settings.cache_clear()
    actual_client=httpx.AsyncClient
    requests=[]
    def respond(req):
        payload=json.loads(req.content);requests.append((str(req.url),payload['model'],req.headers['authorization']))
        if req.url.path=='/v1/embeddings':
            assert payload['input']==['passage: test']
            return httpx.Response(200,json={'data':[{'index':0,'embedding':[0.1]*1024}]})
        return httpx.Response(200,json={'results':[{'index':1,'relevance_score':0.1},{'index':0,'relevance_score':0.9}]})
    monkeypatch.setattr('backend.app.providers.client.httpx.AsyncClient',lambda **kw:actual_client(transport=httpx.MockTransport(respond),**kw))
    f=RetrievalClient()
    assert len((await f.get_embeddings(['test'],mock=False))[0])==1024
    assert (await f.rerank('test',['test','other'],mock=False))[0][0]==0
    assert requests==[
        ('https://provider.test/v1/embeddings','embedding-model','Bearer test-key'),
        ('https://provider.test/v1/rerank','reranker-model','Bearer test-key'),
    ]

@pytest.mark.asyncio
async def test_slow_provider_deadline_is_enforced(monkeypatch):
    import time
    class Gateway:
        async def generate_step(self,**kw):
            await asyncio.sleep(1)
    started=time.monotonic()
    with pytest.raises(asyncio.TimeoutError):
        await generate_bounded(ModelRouter(),Gateway(),[],None,time.monotonic()+0.02)
    assert time.monotonic()-started<0.5

@pytest.mark.asyncio
async def test_evidence_limit_applies_before_model_exposure(paper,monkeypatch):
    from backend.app.core.config import AnsweringConfig
    from backend.app.retrieval.context import pack_evidence
    from backend.app.cache.paper_store import get_paper_chunks
    cfg = AnsweringConfig.model_construct(max_unique_parent_evidence=0, max_context_bytes=12000, max_spans=24)
    view = pack_evidence([], chunks=get_paper_chunks(paper, 'owner'), paper_id=paper, owner_id='owner', source_version='v1', config=cfg)
    assert view.spans == []

@pytest.mark.asyncio
@pytest.mark.parametrize('model', ['chat-model'])
async def test_llm_client_explicitly_requests_nonstreaming_json(monkeypatch, model):
    """LLMClient uses stream=False when on_chunk is omitted."""
    from backend.app.providers.client import LLMClient
    actual_client = httpx.AsyncClient
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if body.get('stream') is not False:
            return httpx.Response(200, headers={'content-type': 'text/event-stream'},
                                  text='data: {"choices":[{"delta":{"content":"OK"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={
            'choices': [{'finish_reason': 'stop', 'message': {
                'content': json.dumps({'answer_blocks': [
                    {'text': 'Source text.', 'evidence_ids': ['p1']}
                ]})
            }}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 8},
        })

    monkeypatch.setattr('backend.app.providers.client.httpx.AsyncClient',
                        lambda **kw: actual_client(transport=httpx.MockTransport(respond), **kw))
    client = LLMClient(api_url='https://provider.test', api_key='test-only')
    result = await client.generate_step(model, [{'role': 'user', 'content': '[p1] Source text.'}], mock=False)
    assert requests[0]['stream'] is False
    assert requests[0]['model'] == model
    assert result['answer_blocks'][0].evidence_ids == ['p1']
    assert result['usage'] == {'input_tokens': 10, 'output_tokens': 8}
