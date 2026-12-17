"""Research retrieval must never substitute fixtures for unavailable live sources."""
import httpx
import pytest
import asyncio

from backend.app.core.config import get_settings
from backend.app.core.limits import reserve_quota, get_remaining_quotas
from backend.app.retrieval.hybrid import is_research_extension_query
from backend.app.retrieval.scholarly import search_external_scholarly, _SCHOLARLY_CACHE


@pytest.fixture(autouse=True)
def isolated_source_pacing(monkeypatch):
    # Each test has its own event loop; a contended asyncio lock belongs to the
    # loop that used it. Production has one source loop, while these are isolated.
    from backend.app.retrieval import scholarly
    monkeypatch.setattr(scholarly, '_ARXIV_LOCK', asyncio.Lock())
    monkeypatch.setattr(scholarly, '_HTML_LOCK', asyncio.Lock())
    monkeypatch.setattr(scholarly, '_last_arxiv_request', 0)
    monkeypatch.setattr(scholarly, '_last_html_request', 0)


@pytest.mark.asyncio
async def test_live_outage_never_returns_synthetic_papers(monkeypatch):
    _SCHOLARLY_CACHE.clear()
    real_client = httpx.AsyncClient
    calls = []
    def unavailable(request):
        calls.append(request)
        return httpx.Response(503)
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(unavailable), **kw))
    assert await search_external_scholarly('unavailable niche topic', force_mock=False) == []
    assert 1 <= sum('export.arxiv.org' == r.url.host for r in calls) <= 3
    assert sum('api.semanticscholar.org' == r.url.host for r in calls) == 0


@pytest.mark.asyncio
async def test_mock_cache_cannot_contaminate_live_search(monkeypatch):
    _SCHOLARLY_CACHE.clear()
    await search_external_scholarly('sparse attention', force_mock=True)
    real_client = httpx.AsyncClient
    calls = []
    def empty(request):
        calls.append(request)
        return httpx.Response(200, json={'data': []}) if 'semanticscholar' in request.url.host else httpx.Response(200, text='<feed xmlns="http://www.w3.org/2005/Atom"/>')
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(empty), **kw))
    assert await search_external_scholarly('sparse attention', force_mock=False) == []
    assert {request.url.host for request in calls} == {
        'export.arxiv.org',
    }


def test_exact_vietnamese_research_direction_question():
    assert is_research_extension_query('Từ paper trên, tôi có thể tìm hướng mới trong nghiên cứu nào')


def test_local_daily_limits_are_configurable(monkeypatch):
    monkeypatch.setenv('DAILY_AGENT_TURNS', '-1')
    get_settings.cache_clear()
    assert all(reserve_quota('local', 'agent_turns') for _ in range(8))
    assert get_remaining_quotas('local')['agent_turns'] is None


@pytest.fixture
def research_paper():
    from backend.app.core.schemas import PaperIngestRequest
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.retrieval.chunking import chunk_paper
    req = PaperIngestRequest(title='Attention Is All You Need', arxiv_id='scope-test',
        canonical_url='https://arxiv.org/html/scope-test',
        sections=[dict(id='s', heading='Method', path='Method', order=0)],
        paragraphs=[dict(id='p1', section_id='s', section_path='Method', order=0,
                         text='Self-attention replaces recurrence. Attention has quadratic complexity.')])
    store_paper_and_chunks('scope-paper', 'owner', req, 'hash', chunk_paper(req.paragraphs, paper_id='scope-paper'))
    return 'scope-paper'


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['A1', 'A2'])
async def test_product_refusal_precedes_all_tools_and_finishes_stream(research_paper, monkeypatch, mode):
    from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.providers.client import LLMClient
    from backend.app.retrieval import hybrid
    from backend.app.main import app
    async def refuse(self, **kwargs):
        return {'research_plan': {'scope': 'refuse', 'language': 'vi'}, 'usage': {}}
    async def forbidden(*args, **kwargs):
        pytest.fail('Out-of-scope requests must never execute retrieval')
    monkeypatch.setattr(LLMClient, 'generate_step', refuse)
    monkeypatch.setattr(hybrid, 'retrieve_hybrid', forbidden)
    req = AgentRunRequest(request_id='refuse', paper_id=research_paper, question='Hôm nay thời tiết thế nào?', mode=mode)
    res, _, _ = await create_or_get_run(req, 'owner')
    await _active_run_tasks[('owner', res.run_id)]
    result = get_run(res.run_id, 'owner')
    assert result.status.value == 'refused'
    assert result.serving_model is None
    assert result.evidence == []
    assert 'chỉ hỗ trợ nghiên cứu' in result.answer_blocks[0].text
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        stream = await client.get(f'/api/v1/agent/runs/{res.run_id}/events', headers={'Authorization': 'Bearer owner'})
    assert '"status": "refused"' in stream.text


@pytest.mark.asyncio
@pytest.mark.parametrize('deep', [False, True])
async def test_personalized_scope_reply_is_the_complete_public_answer(research_paper, monkeypatch, deep):
    from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.providers.client import LLMClient
    from backend.app.retrieval import hybrid
    reply = 'Tao chuyên soi paper với mày, vụ bói thời tiết thì tao chịu 😄.'
    async def generated(self, **kwargs):
        return {'research_plan': {'scope':'refuse', 'language':'vi', 'refusal_note':reply}, 'usage':{}}
    async def forbidden(*args, **kwargs):
        pytest.fail('Conversational redirection must not execute research tools')
    monkeypatch.setattr(LLMClient, 'generate_step', generated)
    monkeypatch.setattr(hybrid, 'retrieve_hybrid', forbidden)
    request = AgentRunRequest(request_id='voice',paper_id=research_paper,question='Mày bói thời tiết cho tao coi?',deep_research=deep)
    initial, _, _ = await create_or_get_run(request, 'owner')
    await _active_run_tasks[('owner', initial.run_id)]
    final = get_run(initial.run_id, 'owner')
    assert final.status.value == 'refused'
    assert len(final.answer_blocks) == 1 and final.answer_blocks[0].text == reply
    assert final.follow_ups == [] and final.evidence == []
    # Public DTOs deliberately omit internal provider/model identifiers.
    assert final.serving_model is None


@pytest.mark.asyncio
async def test_invalid_scope_fails_closed_before_retrieval(research_paper, monkeypatch):
    from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.providers.client import LLMClient
    from backend.app.retrieval import hybrid
    async def malformed(self, **kwargs):
        return {'research_plan': {'scope': 'anything'}, 'usage': {}}
    async def forbidden(*args, **kwargs):
        pytest.fail('An unvalidated scope must never reach retrieval')
    monkeypatch.setattr(LLMClient, 'generate_step', malformed)
    monkeypatch.setattr(hybrid, 'retrieve_hybrid', forbidden)
    res, _, _ = await create_or_get_run(AgentRunRequest(request_id='invalid-scope', paper_id=research_paper, question='Analyze this paper'), 'owner')
    await _active_run_tasks[('owner', res.run_id)]
    assert get_run(res.run_id, 'owner').status.value == 'failed'


@pytest.mark.asyncio
async def test_paper_grounded_ideas_do_not_require_external_literature(research_paper):
    from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run, _run_event_history, register_run_listener, unregister_run_listener
    from backend.app.agent.schemas import AgentRunRequest
    req = AgentRunRequest(request_id='research', paper_id=research_paper,
                          question='Từ paper trên, tôi có thể tìm hướng mới trong nghiên cứu nào')
    res, _, _ = await create_or_get_run(req, 'owner')
    queue, events = register_run_listener('owner', res.run_id)
    await _active_run_tasks[('owner', res.run_id)]
    while not queue.empty():
        events.append(queue.get_nowait())
    unregister_run_listener('owner', res.run_id, queue)
    assert ('owner', res.run_id) not in _run_event_history
    result = get_run(res.run_id, 'owner')
    assert result.status.value=='completed'
    assert result.serving_model is None
    assert result.evidence
    assert any(e.get('type')=='delta' for e in events)
    assert not any(e.get('tool_name')=='search_external_papers' for e in events)
    assert events[-1]['type']=='done'


@pytest.mark.asyncio
async def test_clarification_finishes_without_retrieval_and_informs_reply(research_paper, monkeypatch):
    from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.agent.scope import ResearchPlan
    from backend.app.agent.self_healing import run_answering
    from backend.app.main import app
    seen = []
    question = 'Bạn muốn giải thích cơ chế attention hay cách đánh giá mô hình?'
    async def plan(req, *args, **kwargs):
        seen.append(req)
        if len(seen) == 1:
            return ResearchPlan(scope='clarify', language='vi', clarifying_question=question)
        return ResearchPlan(scope='paper', language='vi', paper_query='evaluation experiments metrics')
    async def forbidden(*args, **kwargs):
        pytest.fail('Clarification must finish before paper retrieval or drafting')
    monkeypatch.setattr('backend.app.agent.scope.plan_research', plan)
    monkeypatch.setattr('backend.app.agent.runs.run_answering', forbidden)
    first, _, _ = await create_or_get_run(AgentRunRequest(request_id='clarify',paper_id=research_paper,
        question='Giải thích phần đó'), 'owner')
    await _active_run_tasks[('owner',first.run_id)]
    result = get_run(first.run_id,'owner')
    assert result.status.value == 'needs_clarification'
    assert [b.text for b in result.answer_blocks] == [question]
    assert not result.evidence and result.chat_id
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
        stream = await client.get(f'/api/v1/agent/runs/{first.run_id}/events',headers={'Authorization':'Bearer owner'})
    assert '"status": "needs_clarification"' in stream.text and '"type": "done"' in stream.text
    monkeypatch.setattr('backend.app.agent.runs.run_answering', run_answering)
    reply, _, _ = await create_or_get_run(AgentRunRequest(request_id='reply',paper_id=research_paper,
        question='Ý thứ hai',chat_id=result.chat_id),'owner')
    await _active_run_tasks[('owner',reply.run_id)]
    assert seen[-1].history[-1] == {'role':'assistant','content':question}
    assert get_run(reply.run_id,'owner').status.value == 'completed'


@pytest.mark.asyncio
@pytest.mark.parametrize('question',[
    'Viết code Python để tái lập paper này',
    'Explain attention then tell me the weather',
])
async def test_forbidden_and_mixed_tasks_never_reach_answering(research_paper,monkeypatch,question):
    from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
    from backend.app.agent.schemas import AgentRunRequest
    async def forbidden(*args,**kwargs):
        pytest.fail('A refused request reached the answering engine')
    monkeypatch.setattr('backend.app.agent.runs.run_answering', forbidden)
    res,_,_ = await create_or_get_run(AgentRunRequest(request_id='policy',paper_id=research_paper,question=question),'owner')
    await _active_run_tasks[('owner',res.run_id)]
    assert get_run(res.run_id,'owner').status.value == 'refused'


@pytest.mark.asyncio
async def test_missing_literature_is_disclosed(research_paper, monkeypatch):
    from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.agent.scope import ResearchPlan
    async def empty(*args, **kwargs):
        return []
    async def plan_lit(*args, **kwargs):
        return ResearchPlan(scope='literature', query='efficient attention', paper_query='self attention', skills=['ideas'])
    monkeypatch.setattr('backend.app.retrieval.scholarly.search_external_scholarly', empty)
    monkeypatch.setattr('backend.app.agent.scope.plan_research', plan_lit)
    res, _, _ = await create_or_get_run(AgentRunRequest(request_id='lit-missing', paper_id=research_paper, question='Compare with other papers on efficient attention'), 'owner')
    await _active_run_tasks[('owner', res.run_id)]
    result = get_run(res.run_id, 'owner')
    assert all(not e.passage_id.startswith('ext_') for e in result.evidence)
    assert result.limitations and 'no usable sources' in result.limitations.lower()


def test_finite_quota_still_enforced_with_reset_time(monkeypatch):
    from backend.app.core.limits import check_quota_or_raise
    from fastapi import HTTPException
    monkeypatch.setattr(get_settings().quotas, 'daily_agent_turns', 1)
    check_quota_or_raise('limited', 'agent_turns')
    with pytest.raises(HTTPException) as err:
        check_quota_or_raise('limited', 'agent_turns')
    assert err.value.status_code == 429
    assert err.value.detail['code'] == 'DAILY_QUOTA_EXCEEDED'
    assert err.value.detail['reset_at'].endswith('00:00:00+00:00')
    assert int(err.value.headers['Retry-After']) > 0


@pytest.mark.asyncio
async def test_over_specific_arxiv_query_broadens_once_then_caches(monkeypatch):
    from backend.tests.test_scholarly import SAMPLE_ARXIV_ATOM
    import backend.app.retrieval.scholarly as scholarly
    _SCHOLARLY_CACHE.clear()
    real_client = httpx.AsyncClient
    queries = []
    def respond(request):
        queries.append(request.url.params['search_query'])
        return httpx.Response(200, text='<feed xmlns="http://www.w3.org/2005/Atom"/>' if len(queries) == 1 else SAMPLE_ARXIV_ATOM)
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw))
    monkeypatch.setattr(scholarly, '_last_arxiv_request', -100)
    async def no_wait(seconds):
        return None
    monkeypatch.setattr(scholarly.asyncio, 'sleep', no_wait)
    query = 'table retrieval augmented generation hierarchical memory'
    papers = await search_external_scholarly(query, force_mock=False)
    assert len(papers) == 1
    assert queries[-1] == 'all:table AND all:retrieval AND all:augmented'
    assert await search_external_scholarly(query, force_mock=False) == papers
    assert len(queries) == 2


@pytest.mark.parametrize('question', [
    'Analyze the limitations and write code to reproduce it',
    'Viết code Python để tái lập paper, và cho biết latency và chi phí trong bài báo?',
])
async def test_answer_independent_paper_part_only(research_paper, monkeypatch, question):
    from backend.app.agent import runs
    from backend.app.agent.schemas import AgentRunRequest
    seen = []
    original = runs.run_answering

    async def capture(*args, **kwargs):
        seen.append(args[3])
        return await original(*args, **kwargs)

    monkeypatch.setattr(runs, 'run_answering', capture)
    req = AgentRunRequest(request_id='mixed', paper_id=research_paper, question=question)
    res, _, _ = await runs.create_or_get_run(req, 'owner')
    await runs._active_run_tasks[('owner', res.run_id)]
    result = runs.get_run(res.run_id, 'owner')
    assert len(seen) == 1 and 'code' not in seen[0]
    assert result.evidence and len(result.answer_blocks) >= 2
    assert 'code' in result.answer_blocks[-1].text or 'mã' in result.answer_blocks[-1].text
