"""Product chat budget, model levels, images and grounded synthesis regressions."""
import base64
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from backend.tests.test_confirmed_regressions import paper
from backend.app.agent.schemas import AgentRunRequest, ImageInput
from backend.app.agent.model_router import ModelRouter, generate_bounded
from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run, get_chat_state
from backend.app.core.db import get_connection

PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aB3sAAAAASUVORK5CYII='


def test_single_model_active():
    assert ModelRouter().get_active_model() == 'chat-model'


def test_images_are_validated_at_request_boundary():
    assert ImageInput(data_url=PNG)
    for url in ['https://example.com/a.png', 'data:image/svg+xml;base64,AAAA', 'data:image/png;base64,AAAA']:
        with pytest.raises(ValidationError):
            ImageInput(data_url=url)
    with pytest.raises(ValidationError):
        AgentRunRequest(request_id='q', paper_id='p', question='Explain image', images=[{'data_url':PNG}]*4)


async def finish(req):
    res, _, _ = await create_or_get_run(req, 'owner')
    await _active_run_tasks[('owner', res.run_id)]
    return get_run(res.run_id, 'owner')


@pytest.mark.asyncio
async def test_chat_usage_accumulates_is_idempotent_and_resets_in_new_chat(paper):
    first_req = AgentRunRequest(request_id='q1', paper_id=paper, question='Explain self-attention')
    first = await finish(first_req)
    assert first.chat_id and first.tokens_used > 0
    repeat, new, conflict = await create_or_get_run(first_req, 'owner')
    assert not new and not conflict and repeat.tokens_used == first.tokens_used
    second = await finish(AgentRunRequest(request_id='q2', paper_id=paper, question='What replaces recurrence?', chat_id=first.chat_id))
    assert second.tokens_used > first.tokens_used
    assert second.follow_ups
    fresh = await finish(AgentRunRequest(request_id='q3', paper_id=paper, question='Explain self-attention'))
    assert fresh.chat_id != first.chat_id
    assert fresh.tokens_used < second.tokens_used


@pytest.mark.asyncio
async def test_full_chat_blocked_and_other_owner_cannot_read_or_use_it(paper):
    first = await finish(AgentRunRequest(request_id='q1', paper_id=paper, question='Explain self-attention'))
    conn = get_connection()
    conn.execute('UPDATE conversations SET tokens_used = 500000 WHERE chat_id = ?', (first.chat_id,)); conn.commit()
    assert get_chat_state(first.chat_id,'attacker') == {}
    with pytest.raises(HTTPException) as err:
        await create_or_get_run(AgentRunRequest(request_id='full', paper_id=paper, question='One more?',chat_id=first.chat_id),'owner')
    assert err.value.status_code == 409
    assert 'new chat' in err.value.detail


@pytest.mark.asyncio
async def test_unconfigured_images_rejected_before_any_inference(paper, monkeypatch):
    """No vision configuration must fail before any main-model inference."""
    monkeypatch.setenv("VISION_MODEL", "")
    from backend.app.core.config import get_settings
    get_settings.cache_clear()
    from backend.app.providers.client import LLMClient
    async def forbidden(self, **kw): pytest.fail('Image rejection must precede inference')
    monkeypatch.setattr(LLMClient,'generate_step',forbidden)
    with pytest.raises(HTTPException,match='not configured') as error:
        await finish(AgentRunRequest(request_id='vision',paper_id=paper,question='Explain figure',images=[{'data_url':PNG}]))
    assert error.value.status_code==422


@pytest.mark.asyncio
async def test_chat_budget_rejects_provider_call_before_exceeding_limit():
    import time
    router=ModelRouter(token_budget=100)
    class Client:
        async def generate_step(self,**kw): pytest.fail('Exhausted chat must not spend tokens')
    with pytest.raises(RuntimeError,match='Chat token budget'):
        await generate_bounded(router,Client(),[{'role':'user','content':'x'}],None,time.monotonic()+10)
    assert router.budget_exhausted


@pytest.mark.asyncio
async def test_failed_provider_attempt_is_accounted(paper, monkeypatch):
    from backend.app.providers.client import LLMClient
    async def broken(self,*args,**kwargs): raise RuntimeError('401 invalid authentication')
    monkeypatch.setattr(LLMClient,'stream_markdown',broken)
    result=await finish(AgentRunRequest(request_id='failed',paper_id=paper,question='Explain attention'))
    assert result.status.value == 'failed'
    assert result.tokens_used > 0 and result.usage_estimated


@pytest.mark.asyncio
async def test_followup_topic_reaches_stream_without_using_history_as_evidence(paper,monkeypatch):
    from backend.app.agent.scope import ResearchPlan
    from backend.app.providers.client import LLMClient
    async def plan(*args,**kwargs):
        return ResearchPlan(scope='paper',paper_query='self attention replacing recurrence')
    monkeypatch.setattr('backend.app.agent.scope.plan_research',plan)
    original=LLMClient.stream_markdown
    seen=[]
    async def stream(self,model,messages,**kwargs):
        seen.append(messages)
        assert self.stage_payload['question_focus']=='self attention replacing recurrence'
        assert 'never a source finding' in messages[-1]['content']
        assert 'Invented prior answer 99.9' not in str(messages)
        return await original(self,model,messages,**kwargs)
    monkeypatch.setattr(LLMClient,'stream_markdown',stream)
    result=await finish(AgentRunRequest(request_id='followup-focus',paper_id=paper,question='Explain that briefly.',
        history=[{'role':'user','content':'What replaces recurrence?'},{'role':'assistant','content':'Invented prior answer 99.9'}]))
    assert result.answer_blocks and len(seen)==1


@pytest.mark.asyncio
@pytest.mark.parametrize('level', ['low','medium','high'])
async def test_legacy_levels_cannot_enable_unconfigured_vision(paper,monkeypatch,level):
    monkeypatch.setenv("VISION_MODEL", "")
    from backend.app.core.config import get_settings
    get_settings.cache_clear()
    from backend.app.providers.client import LLMClient
    async def forbidden(self,**kw): pytest.fail('No image-capability fallback')
    monkeypatch.setattr(LLMClient,'generate_step',forbidden)
    with pytest.raises(HTTPException,match='not configured'):
        await finish(AgentRunRequest(request_id='image-'+level,paper_id=paper,question='Explain image',
                                    images=[{'data_url':PNG}],level=level))


def test_specific_explanation_is_not_misrouted_to_overview():
    from backend.app.retrieval.hybrid import is_overview_query
    assert is_overview_query('Explain this paper')
    assert not is_overview_query('Explain the retrieval algorithm and ablation design in this paper')
    assert not is_overview_query('Explain equation 4 from the paper step by step')


@pytest.mark.asyncio
async def test_streaming_context_receives_paper_evidence(paper):
    from backend.app.agent.self_healing import run_answering
    from backend.app.providers.client import LLMClient
    class Client(LLMClient):
        async def stream_markdown(self, model, messages, *, on_delta=None, max_tokens=None, mock=None):
            transcript = '\n'.join(m.get('content') or '' for m in messages)
            assert 'Self-attention replaces recurrence.' in transcript
            return {'text': 'Self-attention replaces recurrence. [p1]', 'finish_reason': 'stop', 'usage': {'input_tokens': 100, 'output_tokens': 20}}
    result = await run_answering('r', paper, 'owner', 'Explain self-attention', gateway=Client(), stream_tokens=True)
    assert result.answer_blocks and result.status.value == 'completed'


def test_500k_chat_budget_and_old_turn_recall(paper):
    import json
    from backend.app.core.config import CHAT_TOKEN_LIMIT
    from backend.app.agent.runs import conversation_history
    assert CHAT_TOKEN_LIMIT == 500000
    conn=get_connection()
    conn.execute("INSERT INTO conversations(chat_id,owner_id,paper_id) VALUES ('long','owner',?)",(paper,))
    for i in range(14):
        q='Remember Orion calibration alpha=0.375' if i==0 else f'Unrelated experiment number {i}'
        answer='Orion calibration alpha is 0.375.' if i==0 else f'Experiment {i} discussion.'
        conn.execute("INSERT INTO runs(run_id,owner_id,paper_id,request_id,request_fingerprint,status,created_at,updated_at,deadline,chat_id,question,answer_blocks) VALUES (?,?,?,?,'fp','completed',?,?,?,'long',?,?)",(f'memory{i}','owner',paper,f'memory{i}',f'2026-11-20T00:{i:02}:00', 'now','later',q,json.dumps([{'text':answer,'evidence_ids':[]}])) )
    conn.commit()
    history=conversation_history('long','owner','What was the Orion calibration alpha?')
    assert any('0.375' in m['content'] for m in history)
    assert any('number 13' in m['content'] for m in history)
    assert conversation_history('long','other-owner','Orion') == []


def test_latex_response_json_preserves_unescaped_tex_commands():
    from backend.app.providers.client import parse_response_content
    raw = r'{"answer_blocks":[{"text":"Use \(\alpha_i=\frac{a}{b}+\beta\) and $$\theta=\sum_i x_i$$.","evidence_ids":["p1"]}],"follow_ups":[]}'
    parsed=parse_response_content(raw)
    assert r'\frac{a}{b}' in parsed['answer_blocks'][0].text
    assert r'\beta' in parsed['answer_blocks'][0].text


def test_latex_json_repair_keeps_valid_escaping_and_plain_newlines():
    import json
    from backend.app.providers.client import parse_response_content
    text = 'Explanation\n\n' + r'\[\begin{aligned}a&=\frac{1}{2}\\b&=\beta_i\end{aligned}\]'
    result=parse_response_content(json.dumps({'answer_blocks':[{'text':text,'evidence_ids':['p1']}]}))
    assert result['answer_blocks'][0].text == text


def test_existing_chat_upgrade_keeps_usage_and_reopens_old_50k_exhaustion(paper):
    from backend.app.core.db import init_db
    conn=get_connection()
    conn.execute("INSERT INTO conversations(chat_id,owner_id,paper_id,tokens_used,exhausted,token_limit) VALUES ('upgrade','owner',?,33934,1,50000)",(paper,));conn.commit()
    init_db()
    state=get_chat_state('upgrade','owner')
    assert state['tokens_used']==33934 and state['token_limit']==500000 and not state['chat_exhausted']


def test_fenced_response_with_prose_inner_quotes_and_double_escaped_math():
    from backend.app.providers.client import parse_response_content
    raw = r'''Here is the analysis.
```json
{"answer_blocks":[{"text":"Example \\(x_i\\) with the query "find the tables".\\n\\nUse \\[x_i=\\frac{a}{b}\\].","evidence_ids":["p1"]}],"follow_ups":["How can we test this?","Which assumption matters?"],"limitations":null}
```'''
    result=parse_response_content(raw)
    assert '"find the tables"' in result['answer_blocks'][0].text
    assert '\n\n' in result['answer_blocks'][0].text
    assert len(result['follow_ups'])==2
    assert 'follow_ups' not in result['answer_blocks'][0].text


@pytest.mark.parametrize('bad_quote', [False, True])
def test_display_math_newlines_do_not_become_spurious_tex_commands(bad_quote):
    import json
    from backend.app.providers.client import parse_response_content
    text = 'Definition\n\n' + r'\[' + '\nr_{t+1} = ' + r'\alpha P^\top r_t' + '\n' + r'\]'
    raw = json.dumps({'answer_blocks':[{'text':text, 'evidence_ids':['p1']}]})
    if bad_quote:
        raw = raw.replace('Definition', 'Use the query "find tables". Definition')
    result = parse_response_content(raw)['answer_blocks'][0].text
    assert '\nr_{t+1}' in result and r'\nr_' not in result
    assert r'\alpha P^\top' in result


@pytest.mark.asyncio
async def test_unified_agent_handles_deep_research_stream(paper):
    from backend.app.agent.self_healing import run_answering
    result = await run_answering('r', paper, 'owner', 'Explain the algorithm in detail', stream_tokens=True)
    assert result.answer_blocks and result.status.value == 'completed'


@pytest.mark.asyncio
async def test_pro_and_max_plans_elevate_chat_window_to_2m(paper):
    import time
    from backend.app.core.config import CHAT_TOKEN_LIMIT, PAID_CHAT_TOKEN_LIMIT
    assert PAID_CHAT_TOKEN_LIMIT == 2_000_000
    free_res = await finish(AgentRunRequest(request_id='free-win', paper_id=paper, question='Summarize'))
    assert free_res.token_limit == CHAT_TOKEN_LIMIT

    conn = get_connection()
    now = time.time()
    conn.execute(
        "INSERT OR REPLACE INTO account_plans(owner_id, plan, expires_at, updated_at) VALUES ('owner', 'pro', ?, ?)",
        (now + 86400, now),
    )
    conn.commit()
    pro_res = await finish(AgentRunRequest(request_id='pro-win', paper_id=paper, question='Summarize'))
    assert pro_res.token_limit == 2_000_000
    assert not pro_res.chat_exhausted

    # Existing exhausted 500k chat expands automatically to 2M when upgraded to Max
    conn.execute("UPDATE conversations SET tokens_used = 500000, exhausted = 1 WHERE chat_id = ?", (free_res.chat_id,))
    conn.execute(
        "INSERT OR REPLACE INTO account_plans(owner_id, plan, expires_at, updated_at) VALUES ('owner', 'max', ?, ?)",
        (now + 86400, now),
    )
    conn.commit()
    state = get_chat_state(free_res.chat_id, 'owner')
    assert state['token_limit'] == 2_000_000
    assert state['chat_exhausted'] is False


@pytest.mark.asyncio
async def test_agent_like_dislike_persists_and_surfaces_in_admin_feedback(paper):
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.core.security import get_current_user, require_admin

    res = await finish(AgentRunRequest(request_id='fb-run-1', paper_id=paper, question='Summarize contributions'))
    conn = get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO accounts(account_id, email, password_hash, full_name, phone, research_interests, verified, created_at) "
        "VALUES('owner', 'voter@example.edu', 'hash', 'Voter One', '', '', 1, 1733011200.0)"
    )
    conn.commit()

    app.dependency_overrides[get_current_user] = lambda: 'owner'
    app.dependency_overrides[require_admin] = lambda: {'account_id': 'admin1', 'role': 'admin'}
    try:
        with TestClient(app) as client:
            r_like = client.post(f"/api/v1/agent/runs/{res.run_id}/feedback", json={'vote': 'like', 'comment': 'Clear'})
            assert r_like.status_code == 200
            assert r_like.json()['vote'] == 'like'

            fetched_run = client.get(f"/api/v1/agent/runs/{res.run_id}")
            assert fetched_run.status_code == 200
            assert fetched_run.json()['user_feedback'] == 'like'

            chat_detail = client.get(f"/api/v1/account/chats/{res.chat_id}")
            assert chat_detail.status_code == 200
            asst_msg = next(m for m in chat_detail.json()['messages'] if m['role'] == 'assistant')
            assert asst_msg['userFeedback'] == 'like'

            # Switch vote to dislike (upserts cleanly instead of duplicating row)
            r_dislike = client.post(f"/api/v1/agent/runs/{res.run_id}/feedback", json={'vote': 'dislike'})
            assert r_dislike.status_code == 200
            assert r_dislike.json()['vote'] == 'dislike'

            admin_fb = client.get('/api/v1/admin/feedback?vote=dislike')
            assert admin_fb.status_code == 200
            body = admin_fb.json()
            assert body['summary']['likes'] == 0
            assert body['summary']['dislikes'] == 1
            assert body['summary']['total_users'] >= 1
            assert body['summary']['voted_users'] == 1
            assert len(body['items']) == 1
            assert body['items'][0]['email'] == 'voter@example.edu'
            assert body['items'][0]['vote'] == 'dislike'
            assert body['items'][0]['question'] == 'Summarize contributions'

            # Clearing vote removes active vote cleanly
            r_clear = client.post(f"/api/v1/agent/runs/{res.run_id}/feedback", json={'vote': None})
            assert r_clear.status_code == 200
            assert r_clear.json()['vote'] is None
            admin_after_clear = client.get('/api/v1/admin/feedback').json()
            assert admin_after_clear['summary']['total'] == 0
    finally:
        app.dependency_overrides.clear()
