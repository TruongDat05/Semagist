"""Product chat budget, model levels, images and grounded synthesis regressions."""
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from backend.tests.test_confirmed_regressions import paper as paper  # shared pytest fixture
from backend.app.agent.schemas import AgentRunRequest, ImageInput, MAX_ATTACHED_IMAGES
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
        AgentRunRequest(request_id='q', paper_id='p', question='Explain image', images=[{'data_url':PNG}]*(MAX_ATTACHED_IMAGES+1))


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


@pytest.mark.asyncio
@pytest.mark.parametrize("instruction", [
    "Explain this more simply for someone with no background.",
    "Giải thích lại dễ hiểu hơn cho người mới.",
])
async def test_simplification_uses_previous_topic_for_retrieval_and_prior_answer_for_context(
    paper, monkeypatch, instruction
):
    from backend.app.agent import self_healing
    from backend.app.providers.client import LLMClient

    first = await finish(AgentRunRequest(request_id="topic", paper_id=paper,
                                         question="How does self-attention replace recurrence?"))
    original = LLMClient.stream_markdown
    retrieve = self_healing.retrieve_hybrid
    queries, prompts = [], []

    async def capture_retrieval(*args, **kwargs):
        queries.append(kwargs)
        return await retrieve(*args, **kwargs)

    async def capture_stream(self, model, messages, **kwargs):
        prompts.append(str(messages))
        return await original(self, model, messages, **kwargs)

    monkeypatch.setattr(self_healing, "retrieve_hybrid", capture_retrieval)
    monkeypatch.setattr(LLMClient, "stream_markdown", capture_stream)
    result = await finish(AgentRunRequest(request_id="simplify", paper_id=paper, chat_id=first.chat_id,
                                          question=instruction))
    assert result.answer_blocks and queries and prompts, result.error_message
    assert all("self-attention" in hit["query"] and instruction not in str(hit) for hit in queries)
    assert first.answer_blocks[0].text[:40] in prompts[0]
    assert "everyday language" in prompts[0] and instruction in prompts[0]
    assert all(instruction.lower() not in step.message.lower() for step in result.step_progress)


def test_simplification_does_not_replace_an_explicit_new_topic():
    from backend.app.agent.scope import simplification_plan
    req = AgentRunRequest(request_id="change", paper_id="p", question="Explain Figure 4 more simply",
                          history=[{"role": "user", "content": "Explain Figure 1"}])
    assert simplification_plan(req, "A paper") is None
    req.history.append({"role": "user", "content": "Make that simpler"})
    req.question = "Explain this in plain English"
    assert simplification_plan(req, "A paper").paper_query == "Explain Figure 1"


def test_simplification_plan_returns_none_on_empty_history():
    from backend.app.agent.scope import simplification_plan
    req = AgentRunRequest(request_id="empty", paper_id="p", question="Explain this more simply for someone with no background", history=[])
    assert simplification_plan(req, "A paper") is None


@pytest.mark.asyncio
async def test_repeated_style_followups_preserve_turn1_topic(paper, monkeypatch):
    from backend.app.agent import self_healing

    first = await finish(AgentRunRequest(
        request_id="chain-1", paper_id=paper,
        question="How does self-attention replace recurrence?",
    ))
    second = await finish(AgentRunRequest(
        request_id="chain-2", paper_id=paper, chat_id=first.chat_id,
        question="Explain this more simply for someone with no background.",
    ))
    third = await finish(AgentRunRequest(
        request_id="chain-3", paper_id=paper, chat_id=first.chat_id,
        question="Make it even shorter.",
    ))
    assert second.answer_blocks and third.answer_blocks

    # Now ask a 4th style follow-up and verify Turn 1's topic is still retained in conversation_history & retrieval.
    retrieve = self_healing.retrieve_hybrid
    queries = []

    async def capture_retrieval(*args, **kwargs):
        queries.append(kwargs)
        return await retrieve(*args, **kwargs)

    monkeypatch.setattr(self_healing, "retrieve_hybrid", capture_retrieval)
    fourth = await finish(AgentRunRequest(
        request_id="chain-4", paper_id=paper, chat_id=first.chat_id,
        question="Nói lại ngắn gọn dễ hiểu hơn đi",
    ))
    assert fourth.answer_blocks and queries
    assert any("self-attention" in q.get("query", "").lower() for q in queries)
    assert any(step.message == "Checked the conversation context." for step in second.step_progress)
    assert any(step.message == "Đã kiểm tra ngữ cảnh hội thoại." for step in fourth.step_progress)


@pytest.mark.asyncio
async def test_non_simplify_paraphrase_defers_fast_plan_and_preserves_facets(paper, monkeypatch):
    from backend.app.agent import scope, self_healing
    from backend.app.providers.client import LLMClient

    history = [
        {"role": "user", "content": "How does self-attention replace recurrence?"},
        {"role": "assistant", "content": "Self-attention relates all positions directly without sequential recurrence."},
    ]
    for q in (
        "Explain this more simply for someone with no background.",
        "Could you break that down without the math?",
    ):
        req = AgentRunRequest(request_id="defer", paper_id=paper, question=q, history=history)
        assert scope.fast_plan_normal_question(req, "Attention Is All You Need") is None

    assert scope.simplification_plan(
        AgentRunRequest(request_id="fig", paper_id=paper, question="Explain Figure 4 more simply", history=history),
        "Attention Is All You Need",
    ) is None
    assert scope.simplification_plan(
        AgentRunRequest(request_id="loop", paper_id=paper, question="Make the training loop shorter", history=history),
        "Attention Is All You Need",
    ) is None

    facets = self_healing._reading_facets(
        "How does self-attention replace recurrence? Explain this more simply for someone with no background.",
        20,
    )
    assert facets and "analogy" in facets[0]

    # Verify plan_research receives full prior topic in scope_payload when generate_bounded is stubbed.
    async def fake_generate_bounded(router, gateway, messages, *args, **kwargs):
        return {
            "research_plan": {
                "scope": "paper",
                "intent": "analysis",
                "skills": ["explain"],
                "paper_query": "self-attention replaces recurrence",
                "resolved_question": "Explain how self-attention replaces recurrence simply",
                "language": "en",
            }
        }

    monkeypatch.setattr(scope, "generate_bounded", fake_generate_bounded)
    gw = LLMClient()
    req = AgentRunRequest(
        request_id="plan-stub", paper_id=paper,
        question="Could you break that down without the math?",
        history=history,
    )
    plan = await scope.plan_research(req, "Attention Is All You Need", ModelRouter(), gw, 9_999_999_999.0, "owner", "run_stub")
    assert plan.scope == "paper"
    assert "self-attention" in plan.paper_query.lower()
    assert any("self-attention" in h["content"].lower() for h in gw.scope_payload["history"])


@pytest.mark.asyncio
async def test_get_run_excludes_images_column_and_422_strips_image_data_urls(paper):
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.core.security import get_current_user
    from backend.app.agent import runs

    res = await finish(AgentRunRequest(request_id="no-img-col", paper_id=paper, question="Summarize contributions"))
    fetched = runs.get_run(res.run_id, "owner")
    assert fetched is not None and fetched.run_id == res.run_id

    app.dependency_overrides[get_current_user] = lambda: "owner"
    try:
        with TestClient(app) as client:
            secret_b64 = "data:image/png;base64,SENSITIVE_BASE64_PAYLOAD_MARKER"
            resp = client.post("/api/v1/agent/runs", json={
                "request_id": "bad-422",
                "paper_id": paper,
                "question": "",
                "images": [{"name": "chart.png", "data_url": secret_b64}],
            })
            assert resp.status_code == 422
            assert "SENSITIVE_BASE64_PAYLOAD_MARKER" not in resp.text
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_one_sentence_vi_overview_never_echoes_question_and_disables_followups(paper):
    from backend.app.agent import scope, skills

    q = "giải thích cho tôi về paper này bằng 1 câu"
    plan = scope.fast_plan_normal_question(
        AgentRunRequest(request_id="vi-1sent-fast", paper_id=paper, question=q),
        "Attention Is All You Need",
    )
    assert plan is not None
    assert plan.follow_up_policy == "none"
    assert plan.depth == "concise"
    assert "abstract" in plan.paper_query.lower() and "main contribution" in plan.paper_query.lower()
    assert skills.resolve_workflow(q).depth == "concise"
    assert scope.simplification_plan(
        AgentRunRequest(request_id="vi-1sent-sim", paper_id=paper, question=q, history=[{"role": "user", "content": "prev"}]),
        "Attention Is All You Need",
    ) is None

    res = await finish(AgentRunRequest(request_id="vi-1sent-run", paper_id=paper, question=q))
    assert res.answer_blocks
    assert res.follow_ups == []
    assert all(
        "«" not in step.message and ".." not in step.message and "giải thích cho tôi" not in step.message.lower()
        for step in (res.step_progress or [])
    )


@pytest.mark.asyncio
async def test_multiturn_vi_en_followups_filter_followups_and_vi_figure_ack(paper):
    from backend.app.agent import scope, self_healing

    history = [
        {"role": "user", "content": "How does self-attention replace recurrence?"},
        {"role": "assistant", "content": "Self-attention connects all tokens directly in parallel."},
    ]
    for q in (
        "tại sao phương pháp lại làm như vậy",
        "còn độ phức tạp thì sao?",
        "what about memory overhead?",
    ):
        assert scope.fast_plan_normal_question(
            AgentRunRequest(request_id="defer-fu", paper_id=paper, question=q, history=history),
            "Attention Is All You Need",
        ) is None

    for q in (
        "Giải thích lại bằng 1 câu",
        "Giải thích ngắn gọn bằng 1 câu",
        "Tóm tắt lại trong 1 câu",
        "Summarize that in one sentence",
    ):
        sp = scope.simplification_plan(
            AgentRunRequest(request_id="sim-1sent", paper_id=paper, question=q, history=history),
            "Attention Is All You Need",
        )
        assert sp is not None and "self-attention" in sp.paper_query.lower()

    filtered = self_healing._filter_follow_ups(
        [
            "How does self-attention replace recurrence?",  # duplicates prior user turn
            "Write Python code to reproduce self-attention?",  # code request
            "Not a question",  # missing '?'
            "What is the complexity of multi-head attention compared to CNNs?",
            "what is the complexity of multi-head attention compared to cnns?",  # case-insensitive duplicate
            "How do positional encodings preserve token order?",
            "A third valid question that should be trimmed by cap?",
        ],
        "Explain attention heads",
        history,
    )
    assert filtered == [
        "What is the complexity of multi-head attention compared to CNNs?",
        "How do positional encodings preserve token order?",
    ]

    vi_fig = await finish(AgentRunRequest(request_id="vi-fig-1", paper_id=paper, question="Giải thích Hình 1 giúp tôi"))
    ack = next(step for step in (vi_fig.step_progress or []) if step.event_type == "acknowledgment")
    assert ack.message == "Đã xác định Hình 1 trong câu hỏi."
