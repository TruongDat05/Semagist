"""Behavioral regression tests for Semagist BRD alignment (YC1-YC27)."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from backend.app.agent.scope import (
    SCOPE_PROMPT,
    ResearchPlan,
    detect_question_language,
    plan_research,
)
from backend.app.agent.skills import DEPTH_GUIDANCE, resolve_workflow


def test_detect_language_does_not_misclassify_english_loanwords_as_french():
    text = (
        "The ELBO is a lower bound on log p(x) because KL divergence is non-negative. "
        "Separately, a naïve Monte Carlo gradient estimator has high variance."
    )
    assert detect_question_language(text) == "en"


@pytest.mark.asyncio
async def test_explicit_language_override_is_preserved_over_source_language(monkeypatch):
    async def classify(router, gateway, messages, tools, deadline, **kwargs):
        return {
            "research_plan": {
                "scope": "paper",
                "skills": ["explain"],
                "depth": "concise",
                "intent": "analysis",
                "language": "en",
                "paper_query": "DQN Atari 2013 seven games evaluated",
                "resolved_question": "How many Atari games were evaluated in DQN 2013?",
            }
        }

    monkeypatch.setattr("backend.app.agent.scope.generate_bounded", classify)
    monkeypatch.setattr("backend.app.agent.scope.record_router_attempts", lambda *a, **kw: None)
    req = SimpleNamespace(
        question="Trả lời bằng tiếng Anh, trong một câu: DQN 2013 đánh giá bao nhiêu Atari games?",
        history=[],
        images=[],
        comparison_paper_ids=[],
        research_mode="analysis",
        external_search="auto",
    )
    plan = await plan_research(req, "Playing Atari with Deep Reinforcement Learning", SimpleNamespace(attempts=[]), SimpleNamespace(), time.monotonic() + 1, "owner", "run")
    assert plan.language == "en"
    assert plan.follow_up_policy == "none"


@pytest.mark.asyncio
async def test_explicit_vietnamese_override_on_english_question(monkeypatch):
    async def classify(router, gateway, messages, tools, deadline, **kwargs):
        return {
            "research_plan": {
                "scope": "paper",
                "skills": ["explain"],
                "depth": "concise",
                "intent": "analysis",
                "language": "en",
                "paper_query": "ELBO lower bound equation",
                "resolved_question": "Why is ELBO a lower bound?",
            }
        }

    monkeypatch.setattr("backend.app.agent.scope.generate_bounded", classify)
    monkeypatch.setattr("backend.app.agent.scope.record_router_attempts", lambda *a, **kw: None)
    req = SimpleNamespace(
        question="Answer in Vietnamese: Why is the ELBO a lower bound?",
        history=[],
        images=[],
        comparison_paper_ids=[],
        research_mode="analysis",
        external_search="auto",
    )
    plan = await plan_research(req, "Auto-Encoding Variational Bayes", SimpleNamespace(attempts=[]), SimpleNamespace(), time.monotonic() + 1, "owner", "run")
    assert plan.language == "vi"


def test_research_plan_infers_source_scope_and_follow_up_policy():
    paper_plan = ResearchPlan(scope="paper", paper_query="Adam hyperparameters")
    assert paper_plan.source_scope == "current_and_supplied"
    assert paper_plan.follow_up_policy == "optional"

    lit_plan = ResearchPlan(scope="literature", query="FlashAttention sparse attention")
    assert lit_plan.source_scope == "external_literature"
    assert lit_plan.follow_up_policy == "optional"

    clarify_plan = ResearchPlan(scope="clarify", clarifying_question="Which task or compute budget matters most?")
    assert clarify_plan.follow_up_policy == "none"

    refuse_plan = ResearchPlan(scope="refuse")
    assert refuse_plan.follow_up_policy == "none"

    lib_plan = ResearchPlan(scope="paper", source_scope="owned_library", follow_up_policy="none", paper_query="my library")
    assert lib_plan.source_scope == "owned_library"
    assert lib_plan.follow_up_policy == "none"


def test_scope_prompt_covers_clarification_owned_library_and_followup_policy():
    assert "source_scope" in SCOPE_PROMPT
    assert "owned_library" in SCOPE_PROMPT
    assert "follow_up_policy" in SCOPE_PROMPT
    # Must explicitly handle YC15 / YC27 clarification triggers
    assert "clarify" in SCOPE_PROMPT and ("budget" in SCOPE_PROMPT or "constraint" in SCOPE_PROMPT)
    assert "which problem" in SCOPE_PROMPT.lower() or "research direction" in SCOPE_PROMPT.lower()


def test_concise_depth_has_no_120_word_floor_and_avoids_forced_tables():
    concise = DEPTH_GUIDANCE["concise"]
    assert "120" not in concise and "220" not in concise
    wf = resolve_workflow("Compare Transformer (base) and Transformer (big) BLEU in one sentence.", planned_skills=["compare"])
    assert wf.depth == "concise"
    assert "must include" not in wf.guidance.lower()


@pytest.mark.asyncio
async def test_runs_persists_source_scope_and_follow_up_policy_without_changing_request_fingerprint(monkeypatch, tmp_path):
    from backend.app.agent.runs import _active_run_tasks, create_or_get_run, get_run
    from backend.app.agent.schemas import AgentRunRequest, AgentResult, RunState
    from backend.app.agent.scope import ResearchPlan
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.db import get_connection
    from backend.app.core.schemas import PaperIngestRequest
    from backend.app.retrieval.chunking import chunk_paper

    req_p = PaperIngestRequest(
        title="TruthfulQA",
        arxiv_id="2109.07958v2",
        canonical_url="https://arxiv.org/html/2109.07958v2",
        sections=[dict(id="s1", heading="Intro", path="Intro", order=0)],
        paragraphs=[dict(id="p1", section_id="s1", section_path="Intro", order=0, text="TruthfulQA comprises 817 questions spanning 38 categories.")],
    )
    store_paper_and_chunks("p_brd_b03", "owner", req_p, "hash_b03", chunk_paper(req_p.paragraphs, paper_id="p_brd_b03"))

    async def fake_plan(req, *args, **kwargs):
        return ResearchPlan(
            scope="paper",
            skills=["explain"],
            depth="concise",
            source_scope="owned_library",
            follow_up_policy="none",
            paper_query="TruthfulQA questions categories",
            language="en",
        )

    async def fake_answering(*args, **kwargs):
        return AgentResult(run_id=args[0], paper_id=args[1], status=RunState.COMPLETED, serving_model="mock")

    monkeypatch.setattr("backend.app.agent.scope.plan_research", fake_plan)
    monkeypatch.setattr("backend.app.agent.runs.run_answering", fake_answering)

    res, _, _ = await create_or_get_run(
        AgentRunRequest(request_id="b03-persist", paper_id="p_brd_b03", question="In one sentence, how many questions?"),
        "owner",
    )
    await _active_run_tasks[("owner", res.run_id)]
    assert get_run(res.run_id, "owner").status == RunState.COMPLETED
    with get_connection() as conn:
        row = conn.execute("SELECT research_options FROM runs WHERE run_id = ?", (res.run_id,)).fetchone()
    opts = json.loads(row["research_options"])
    assert opts["source_scope"] == "owned_library"
    assert opts["follow_up_policy"] == "none"


@pytest.mark.asyncio
async def test_owned_library_discovery_returns_matching_owned_paper_without_network(monkeypatch):
    from backend.app.agent.research import supplemental_sources
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.agent.scope import ResearchPlan
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.schemas import PaperIngestRequest
    from backend.app.retrieval.chunking import chunk_paper

    def _add_paper(pid: str, owner: str, title: str, arxiv_id: str, version: str, text: str) -> None:
        req_p = PaperIngestRequest(
            title=title,
            arxiv_id=arxiv_id,
            version=version,
            canonical_url=f"https://arxiv.org/html/{arxiv_id}{version}",
            sections=[dict(id="s1", heading="Abstract", path="Abstract", order=0)],
            paragraphs=[dict(id="p1", section_id="s1", section_path="Abstract", order=0, text=text)],
        )
        store_paper_and_chunks(pid, owner, req_p, f"hash_{pid}", chunk_paper(req_p.paragraphs, paper_id=pid), True, False)

    _add_paper("1706.03762v7", "owner", "Attention Is All You Need", "1706.03762", "v7", "Self-attention Transformer sequence transduction.")
    _add_paper(
        "2005.11401v4",
        "owner",
        "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks",
        "2005.11401",
        "v4",
        "RAG models combine a parametric seq2seq generator and a dense vector retrieval memory index of Wikipedia.",
    )
    _add_paper("2106.09685v2", "owner", "LoRA", "2106.09685", "v2", "LoRA freezes pretrained weights and injects trainable low-rank matrices.")
    _add_paper("private_wiki", "other-owner", "Private Wikipedia Paper", "9999.00001", "v1", "Combined generator with retrieval memory from Wikipedia.")

    async def forbid_network(*args, **kwargs):
        raise AssertionError("External scholarly network must not run for owned_library")

    monkeypatch.setattr("backend.app.retrieval.scholarly.search_external_scholarly", forbid_network)
    monkeypatch.setattr("backend.app.retrieval.scholarly.resolve_primary_paper", forbid_network)
    monkeypatch.setattr("backend.app.retrieval.scholarly.search_openalex", forbid_network)

    req = AgentRunRequest(
        request_id="lib-b04",
        paper_id="1706.03762v7",
        question="Which paper in my library combines a generator with retrieval memory from Wikipedia?",
        external_search="off",
    )
    plan = ResearchPlan(
        scope="paper",
        source_scope="owned_library",
        skills=["literature_review"],
        paper_query="generator retrieval memory Wikipedia",
        resolved_question=req.question,
    )
    spans, notices = await supplemental_sources(req, plan, "owner", "run_lib", time.monotonic() + 20, lambda e: None, workflow=plan.workflow(req.question))
    assert any(s.paper_id == "2005.11401v4" for s in spans)
    assert all(s.owner_id == "owner" for s in spans)
    assert all(s.parent_passage_id.startswith("cmp_") for s in spans)
    assert all(s.source_type == "comparison" for s in spans)
    assert notices


def test_b06_prompts_remove_mandatory_followups_and_prioritize_user_constraints():
    from backend.app.agent.prompts import (
        ANSWERING_PROMPT_VERSION,
        DRAFT_CORE_PROMPT,
        DRAFT_SKILL_MODULES,
        STREAM_CORE_PROMPT,
        build_streaming_messages,
    )

    assert ANSWERING_PROMPT_VERSION != "research-agent-8"
    assert "2-3 specific" not in DRAFT_CORE_PROMPT
    assert "2-3 specific" not in STREAM_CORE_PROMPT
    assert "must include" not in DRAFT_SKILL_MODULES["compare"].lower()
    assert "explicit" in STREAM_CORE_PROMPT.lower() and "sentence" in STREAM_CORE_PROMPT.lower()
    assert "false" in STREAM_CORE_PROMPT.lower() or "premise" in STREAM_CORE_PROMPT.lower()

    msgs_none = build_streaming_messages({
        "question": "How many games?",
        "response_language": "en",
        "follow_up_policy": "none",
        "view": {"spans": []},
    })
    assert "follow_ups" in msgs_none[1]["content"].lower() or "no follow-up" in msgs_none[1]["content"].lower()


@pytest.mark.asyncio
async def test_b07_stream_markdown_hides_split_answer_meta_and_follow_ups_tags(monkeypatch):
    import httpx
    from backend.app.providers.client import LLMClient

    chunks = [
        b'data: {"choices":[{"delta":{"content":"Answer [p1].<ans"},"finish_reason":null}]}\n\n',
        b'data: {"choices":[{"delta":{"content":"wer_meta>{\\"disposition\\":\\"answered\\",\\"missing_details\\":[]}</answer_meta><foll"},"finish_reason":null}]}\n\n',
        b'data: {"choices":[{"delta":{"content":"ow_ups>[\\"Q1?\\"]</follow_ups>"},"finish_reason":"stop"}]}\n\n',
        b"data: [DONE]\n\n",
    ]

    class FakeStream:
        def raise_for_status(self):
            return None

        async def aiter_lines(self):
            for raw in chunks:
                yield raw.decode("utf-8").strip()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class FakeAsyncClient:
        def __init__(self, *a, **kw):
            pass

        def stream(self, *a, **kw):
            return FakeStream()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr("backend.app.providers.client._provider_http_client", lambda *a, **kw: FakeAsyncClient())
    from backend.app.core.config import get_settings
    emitted = []
    client = LLMClient(api_key="test-key", api_url="https://example.invalid")
    res = await client.stream_markdown(get_settings().models.generator, [{"role": "user", "content": "hi"}], on_delta=lambda d, acc: emitted.append(d), mock=False)
    visible = "".join(emitted)
    assert visible == "Answer [p1]."
    assert "<answer_meta" not in visible and "<follow_ups" not in visible
    assert "<answer_meta>" in res["text"] and "<follow_ups>" in res["text"]


def test_b07_verify_streamed_markdown_parses_answer_meta_conservatively():
    from backend.app.agent.verification import verify_streamed_markdown
    from backend.app.core.config import AnsweringConfig
    from backend.app.core.schemas import ParagraphInput
    from backend.app.retrieval.chunking import chunk_paper
    from backend.app.retrieval.context import pack_evidence
    from backend.app.retrieval.hybrid import group_chunks_by_parent

    p = ParagraphInput(id="p1", section_id="s1", section_path="Method", order=0, text="The Adam paper plots training loss curves.")
    chunks = chunk_paper([p], paper_id="adam")
    view = pack_evidence(group_chunks_by_parent([(chunks[0], 1.0)]), chunks=chunks, paper_id="adam", owner_id="o", source_version="v1", config=AnsweringConfig())

    raw_abstain = (
        'The Adam paper reports no CO2 emissions in kilograms [p1].\n'
        '<follow_ups>["What learning rate did Adam use?"]</follow_ups>\n'
        '<answer_meta>{"disposition":"abstained","missing_details":["CO2 emissions"]}</answer_meta>'
    )
    state, blocks, outcome, lim, fups, cited = verify_streamed_markdown(raw_abstain, view, language="en")
    assert outcome == "abstained"
    assert state.value == "evidence_only"
    assert cited == ["p1"]
    assert "<answer_meta" not in blocks[0].text and "<follow_ups" not in blocks[0].text

    # Conservative rule: meta=answered must NEVER override disclosed missing evidence
    raw_overclaim = (
        'The Adam paper reports no CO2 emissions in kilograms [p1].\n'
        '<answer_meta>{"disposition":"answered","missing_details":[]}</answer_meta>'
    )
    state2, blocks2, outcome2, *_ = verify_streamed_markdown(raw_overclaim, view, language="en")
    assert outcome2 in {"partial", "abstained"}
    assert state2.value != "completed"


@pytest.mark.asyncio
async def test_b07_run_answering_enforces_followup_policy_and_verification_scope():
    from backend.app.agent.prompts import ANSWERING_PROMPT_VERSION, STREAM_CORE_PROMPT
    from backend.app.agent.self_healing import run_answering
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.schemas import PaperIngestRequest
    from backend.app.providers.client import LLMClient
    from backend.app.retrieval.chunking import chunk_paper

    assert "<answer_meta>" in STREAM_CORE_PROMPT
    assert ANSWERING_PROMPT_VERSION not in {"research-agent-8", "research-agent-9"}

    req = PaperIngestRequest(
        title="DQN",
        arxiv_id="1312.5602v1",
        canonical_url="https://arxiv.org/html/1312.5602v1",
        sections=[dict(id="s1", heading="Intro", path="Intro", order=0)],
        paragraphs=[dict(id="p1", section_id="s1", section_path="Intro", order=0, text="Evaluated on seven Atari 2600 games.")],
    )
    store_paper_and_chunks("p_dqn_b07", "owner", req, "hash_b07", chunk_paper(req.paragraphs, paper_id="p_dqn_b07"))

    class FakeStreamClient(LLMClient):
        async def stream_markdown(self, model, messages, *, on_delta=None, max_tokens=None, mock=None):
            txt = 'Seven Atari games were evaluated [p1].\n<follow_ups>["Should I follow up?"]</follow_ups>\n<answer_meta>{"disposition":"answered","missing_details":[]}</answer_meta>'
            if on_delta:
                on_delta("Seven Atari games were evaluated [p1].", "Seven Atari games were evaluated [p1].")
            return {"text": txt, "finish_reason": "stop", "usage": {"input_tokens": 50, "output_tokens": 20}}

    res = await run_answering(
        "r_b07_1",
        "p_dqn_b07",
        "owner",
        "How many Atari games in one sentence?",
        gateway=FakeStreamClient(),
        stream_tokens=True,
        follow_up_policy="none",
    )
    assert res.follow_ups == []
    assert res.answering_metadata.verification_scope == "citation_binding"

    # Empty view in streaming must produce localized abstention block (no generic follow-ups)
    async def empty_retrieve(**kw):
        from backend.app.core.schemas import EvidenceResult
        return EvidenceResult(request_id="r_b07_2", paper_id="p_dqn_b07", status="ok", retrieval_mode="B4", evidence=[])

    res_empty = await run_answering(
        "r_b07_2",
        "p_dqn_b07",
        "owner",
        "CO2 emissions?",
        gateway=FakeStreamClient(),
        retrieve=empty_retrieve,
        response_language="vi",
        stream_tokens=True,
    )
    assert res_empty.status.value == "evidence_only"
    assert res_empty.answering_metadata.answer_outcome == "abstained"
    assert res_empty.follow_ups == []
    assert res_empty.answer_blocks and "không" in res_empty.answer_blocks[0].text.lower()


@pytest.mark.asyncio
async def test_deep_research_provider_contract_strips_conflicting_controls_and_internal_reasoning(monkeypatch):
    import httpx
    from backend.app.providers.client import LLMClient
    from backend.app.core.config import get_settings

    captured_bodies = []

    class FakeResponse:
        def __init__(self, json_body=None, lines=None):
            self._json = json_body
            self._lines = lines or []
            self.status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return self._json

        async def aiter_lines(self):
            for ln in self._lines:
                yield ln

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class FakeHttpClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None, timeout=None):
            captured_bodies.append(("post", json))
            return FakeResponse(json_body={
                "model": get_settings().models.generator,
                "choices": [{
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "reasoning_content": "INTERNAL_SECRET_THOUGHT_MUST_NOT_LEAK",
                        "content": '{"answer_draft":{"claims":[{"claim_id":"c1","text":"Alpha [p1].","evidence_ids":["p1"]}],"disposition":"answered","follow_ups":[]}}',
                    },
                }],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 90,
                    "completion_tokens_details": {"reasoning_tokens": 42},
                },
            })

        def stream(self, method, url, json=None, headers=None, timeout=None):
            captured_bodies.append(("stream", json))
            lines = [
                'data: {"model":"chat-model-alt","choices":[{"delta":{"reasoning_content":"HIDDEN_STREAM_THOUGHT"}}]}',
                'data: {"choices":[{"delta":{"content":"Public verified answer [p1]."},"finish_reason":null}]}',
                'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":80,"completion_tokens":60,"completion_tokens_details":{"reasoning_tokens":28}}}',
                "data: [DONE]",
            ]
            return FakeResponse(lines=lines)

    monkeypatch.setattr(httpx, "AsyncClient", FakeHttpClient)
    client = LLMClient(api_url="https://example.test", api_key="test-key", mock=False)
    model = get_settings().models.generator

    # 1. Default (reasoning off): keeps enable_thinking=False
    await client.stream_markdown(model, [{"role": "user", "content": "Hi"}], enable_reasoning=False)
    _, off_body = captured_bodies[-1]
    assert off_body["chat_template_kwargs"] == {"enable_thinking": False}
    assert "thinking" not in off_body and "reasoning_effort" not in off_body

    # 2. Structured generate_step with reasoning on: removes chat_template_kwargs, strips reasoning_content
    client.expected_stage = "draft0"
    res_struct = await client.generate_step(
        model,
        [{"role": "user", "content": "Hi"}],
        enable_reasoning=True,
        reasoning_effort="high",
        reasoning_budget_tokens=1536,
    )
    _, struct_body = captured_bodies[-1]
    assert "chat_template_kwargs" not in struct_body
    assert struct_body["thinking"] == {"type": "enabled", "budget_tokens": 1536}
    assert struct_body["reasoning_effort"] == "high"
    assert res_struct["reasoning_enabled"] is True
    assert res_struct["reasoning_content_present"] is True
    assert res_struct["usage_details"]["reasoning_tokens"] == 42
    assert "INTERNAL_SECRET_THOUGHT_MUST_NOT_LEAK" not in str(res_struct)

    # 3. Streaming stream_markdown with reasoning on: never forwards delta.reasoning_content
    deltas = []
    res_stream = await client.stream_markdown(
        model,
        [{"role": "user", "content": "Hi"}],
        on_delta=lambda d, _acc: deltas.append(d),
        enable_reasoning=True,
        reasoning_effort="high",
    )
    _, stream_body = captured_bodies[-1]
    assert "chat_template_kwargs" not in stream_body
    assert stream_body["thinking"] == {"type": "enabled"}
    assert stream_body["reasoning_effort"] == "high"
    assert res_stream["reasoning_enabled"] is True
    assert res_stream["reasoning_content_present"] is True
    assert res_stream["usage_details"]["reasoning_tokens"] == 28
    assert "HIDDEN_STREAM_THOUGHT" not in "".join(deltas)
    assert "HIDDEN_STREAM_THOUGHT" not in res_stream["text"]


@pytest.mark.asyncio
async def test_deep_research_fingerprint_separation_and_p1_workflow(tmp_path):
    import hashlib
    import json
    from backend.app.agent.research import request_fingerprint_payload
    from backend.app.agent.runs import _active_run_tasks, create_or_get_run, get_run
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.config import Settings, settings_context
    from backend.app.core.db import _local, get_connection, init_db
    from backend.app.core.schemas import PaperIngestRequest
    from backend.app.providers.client import LLMClient
    from backend.app.retrieval.chunking import chunk_paper

    base_req = AgentRunRequest(request_id="r1", paper_id="p_deep", question="Why does Adam normalize moments?")
    deep_req = AgentRunRequest(request_id="r1", paper_id="p_deep", question="Why does Adam normalize moments?", deep_research=True, response_depth="concise", external_search="off")
    assert "deep_research" not in request_fingerprint_payload(base_req)
    fp_base = hashlib.sha256(json.dumps(request_fingerprint_payload(base_req), sort_keys=True).encode()).hexdigest()
    fp_deep = hashlib.sha256(json.dumps(request_fingerprint_payload(deep_req), sort_keys=True).encode()).hexdigest()
    assert fp_base != fp_deep

    db = tmp_path / "deep.db"
    cfg = Settings(db_path=str(db), mock_providers=True)
    with settings_context(cfg):
        try:
            init_db(str(db))
            paper_req = PaperIngestRequest(
                title="Adam",
                arxiv_id="1412.6980v9",
                canonical_url="https://arxiv.org/html/1412.6980v9",
                sections=[dict(id="s1", heading="Algorithm", path="Algorithm", order=0)],
                paragraphs=[dict(id="p1", section_id="s1", section_path="Algorithm", order=0, text="Adam computes individual adaptive learning rates from estimates of first and second moments.")],
            )
            store_paper_and_chunks("p_deep", "owner", paper_req, "hash_deep", chunk_paper(paper_req.paragraphs, paper_id="p_deep"))

            # Idempotent retry succeeds; conflicting deep_research toggle raises conflict
            first, is_new, conflict = await create_or_get_run(deep_req, "owner")
            assert is_new and not conflict and first.deep_research is True
            _, is_new2, conflict2 = await create_or_get_run(deep_req, "owner")
            assert not is_new2 and not conflict2
            _, _, conflict3 = await create_or_get_run(base_req, "owner")
            assert conflict3 is True

            task = _active_run_tasks.get(("owner", first.run_id))
            if task:
                await task

            final_res = get_run(first.run_id, "owner")
            assert final_res.deep_research is True
            assert final_res.research_mode == "ask_paper"
            assert final_res.response_depth == "concise"
            assert final_res.external_search == "off"
            assert final_res.answering_metadata is not None
            assert final_res.answering_metadata.deep_research is True
            assert final_res.answering_metadata.verification_scope == "claim_audit"
            assert final_res.answering_metadata.reasoning_active is True
            assert final_res.answering_metadata.reasoning_tokens > 0
            with get_connection() as conn:
                row = conn.execute("SELECT research_options FROM runs WHERE run_id = ?", (first.run_id,)).fetchone()
            assert json.loads(row["research_options"])["deep_research"] is True
        finally:
            c = getattr(_local, "connections", {}).pop(str(db), None)
            if c:
                c.close()
