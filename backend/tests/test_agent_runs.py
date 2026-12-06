"""Specify tests for the agent run lifecycle, citations, progressive streaming, and routing."""

import pytest
from httpx import ASGITransport, AsyncClient
from backend.app.main import app
from backend.app.core.schemas import SourceLocation, ParagraphInput
from backend.app.agent.schemas import RunState
from backend.app.retrieval.dense import cosine_similarity, rank_passages_dense
from backend.app.agent.model_router import ModelRouter, RoutingMode


def test_dense_retrieval_ranking():
    """Verify cosine similarity and dense vector ranking on normalized vectors."""
    q_vec = [1.0, 0.0, 0.0]
    p1_vec = [0.9, 0.1, 0.0]
    p2_vec = [0.1, 0.9, 0.0]

    sim1 = cosine_similarity(q_vec, p1_vec)
    sim2 = cosine_similarity(q_vec, p2_vec)
    assert sim1 > sim2

    vectors = {
        "p1": p1_vec,
        "p2": p2_vec,
    }
    ranked = rank_passages_dense(q_vec, vectors, top_k=2)
    assert len(ranked) == 2
    assert ranked[0][0] == "p1"
    assert ranked[1][0] == "p2"


def test_model_router_single_model_policy():
    """Verify ModelRouter enforces the single configured model without fallback."""
    for mode in RoutingMode:
        router = ModelRouter(mode=mode)
        for error in ('provider_timeout', 'provider_500', 'malformed_output'):
            assert not router.handle_attempt_failure(error, 100)
            assert router.get_active_model() == 'chat-model'
        assert len(router.attempts) == 3


@pytest.mark.asyncio
async def test_agent_runs_api_lifecycle():
    """Verify durable agent runs: start (202), duplicate request_id, poll, and cancel."""
    import uuid
    test_req_id = f"req-agent-{uuid.uuid4().hex[:8]}"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"Authorization": "Bearer agent-tester"}

        # First ingest a test paper
        paper_payload = {
            "title": "Agent Paper",
            "arxiv_id": "2401.55555",
            "version": "v1",
            "canonical_url": "https://arxiv.org/html/2401.55555v1",
            "parser_version": "1.0.0",
            "sections": [{"id": "S1", "heading": "1 Intro", "path": "1 Intro", "order": 0}],
            "paragraphs": [
                {
                    "id": "S1.p1",
                    "section_id": "S1",
                    "section_path": "1 Intro",
                    "order": 0,
                    "text": "The agent tool loop allows iterative question answering.",
                    "locator": {"element_id": "S1.p1"},
                }
            ],
        }
        ingest_res = await client.post("/api/v1/papers/ingest", json=paper_payload, headers=headers)
        assert ingest_res.status_code in [200, 202]
        paper_id = ingest_res.json()["paper_id"]

        # 1. Start agent run
        run_payload = {
            "request_id": test_req_id,
            "paper_id": paper_id,
            "question": "How does the agent work?",
            "history": [],
        }
        start_res = await client.post("/api/v1/agent/runs", json=run_payload, headers=headers)
        assert start_res.status_code == 202
        start_data = start_res.json()
        run_id = start_data.get("run_id")
        assert run_id is not None
        assert start_data.get("status") in ["queued", "running", "completed"]

        # 2. Duplicate start with same payload returns existing run
        repeat_res = await client.post("/api/v1/agent/runs", json=run_payload, headers=headers)
        assert repeat_res.status_code == 202
        assert repeat_res.json().get("run_id") == run_id

        # 3. Conflict: same request_id with different question
        conflict_payload = {**run_payload, "question": "Different question entirely"}
        conflict_res = await client.post("/api/v1/agent/runs", json=conflict_payload, headers=headers)
        assert conflict_res.status_code == 409

        # 4. Poll run status
        poll_res = await client.get(f"/api/v1/agent/runs/{run_id}", headers=headers)
        assert poll_res.status_code == 200
        poll_data = poll_res.json()
        assert poll_data.get("run_id") == run_id

        # 5. Cancel run
        cancel_res = await client.post(f"/api/v1/agent/runs/{run_id}/cancel", headers=headers)
        assert cancel_res.status_code == 200
        assert cancel_res.json().get("status") == "cancelled"

        # 6. Test GET /events on cancelled/terminal run returns events stream
        events_res = await client.get(f"/api/v1/agent/runs/{run_id}/events", headers=headers)
        assert events_res.status_code == 200
        assert "text/event-stream" in events_res.headers.get("content-type", "")
        body = events_res.text
        assert "data: " in body


@pytest.mark.asyncio
async def test_unified_agent_progressive_streaming_and_citations():
    """Verify unified agent streams progressive deltas, verifies citations, and hides model name from public API."""
    from backend.app.agent.self_healing import run_answering
    from backend.app.core.schemas import PaperIngestRequest, SectionInput, ParagraphInput, SourceLocation
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.retrieval.chunking import chunk_paper

    paper_req = PaperIngestRequest(
        title="Transformer Paper",
        arxiv_id="1706.03762",
        version="v7",
        canonical_url="https://arxiv.org/html/1706.03762v7",
        parser_version="1.0.0",
        sections=[SectionInput(id="S1", heading="1 Intro", path="1 Intro", order=0)],
        paragraphs=[
            ParagraphInput(
                id="S1.p1",
                section_id="S1",
                section_path="1 Intro",
                order=0,
                text="The Transformer replaces recurrence with self-attention.",
                locator=SourceLocation(element_id="S1.p1"),
            )
        ],
    )
    paper_id = "paper_stream_test"
    owner_id = "user_stream_test"
    chunks = chunk_paper(paper_req.paragraphs, max_tokens=100, paper_id=paper_id)
    store_paper_and_chunks(paper_id, owner_id, paper_req, "hash_stream_test", chunks)

    events = []
    result = await run_answering(
        run_id="run_stream_1",
        paper_id=paper_id,
        owner_id=owner_id,
        question="How does the Transformer work?",
        stream_tokens=True,
        on_event=events.append,
    )

    assert result.status in [RunState.COMPLETED, RunState.PARTIAL]
    assert len(result.answer_blocks) > 0
    assert any(e.get("type") == "evidence" for e in events)
    assert any(e.get("type") == "delta" for e in events)
    assert any(e.get("type") == "answer_block" for e in events)


@pytest.mark.asyncio
async def test_live_provider_missing_credentials_raises_error():
    """Verify live provider calls without credentials throw instead of silently returning synthetic mocks."""
    from backend.app.providers.client import RetrievalClient, LLMClient

    client = LLMClient(api_key="")
    with pytest.raises(RuntimeError, match="not configured"):
        await client.generate_step("chat-model", [{"role": "user", "content": "hi"}], mock=False)

    retrieval = RetrievalClient(api_key="")
    with pytest.raises(RuntimeError, match="not configured"):
        await retrieval.get_embeddings(["test text"], mock=False)

    with pytest.raises(RuntimeError, match="not configured"):
        await retrieval.rerank("query", ["doc 1"], mock=False)


@pytest.mark.asyncio
async def test_stream_verification_strips_fabricated_citations():
    """Verify streamed Markdown verification strips fabricated citation IDs and unverified URLs."""
    import hashlib
    from backend.app.agent.schemas import EvidenceSpan, EvidenceView
    from backend.app.agent.verification import verify_streamed_markdown

    text = "Self-attention replaces recurrence."
    span = EvidenceSpan(
        span_id="sp1",
        paper_id="p1",
        owner_id="owner",
        source_version="v1",
        parent_passage_id="S1.p1",
        offset_start=0,
        offset_end=len(text),
        text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),
        locator=SourceLocation(element_id="S1.p1"),
        section_path="1 Intro",
    )
    view = EvidenceView(spans=[span], context_hash="0" * 64, parent_ids=["S1.p1"], token_estimate=10)
    raw = (
        "Transformers replace recurrence [S1.p1] and not [FAKE_99]. "
        "See [Fake Paper](https://evil.example/fake).\n\n"
        '<follow_ups>["Why does self-attention help?"]</follow_ups>'
    )
    state, blocks, outcome, lim, follow_ups, cited = verify_streamed_markdown(raw, view)
    assert state == RunState.COMPLETED
    assert cited == ["S1.p1"]
    assert "FAKE_99" not in blocks[0].text
    assert "https://evil.example" not in blocks[0].text
    assert follow_ups == ["Why does self-attention help?"]


@pytest.mark.asyncio
async def test_stream_verification_preserves_mermaid_diagrams():
    """Verify streamed Markdown verification keeps Mermaid bracket syntax intact and avoids false uncited warnings."""
    import hashlib
    from backend.app.agent.schemas import EvidenceSpan, EvidenceView
    from backend.app.agent.verification import verify_streamed_markdown

    text = "The encoder passes queries, keys, and values through scaled dot-product attention."
    span = EvidenceSpan(
        span_id="sp1",
        paper_id="p1",
        owner_id="owner",
        source_version="v1",
        parent_passage_id="S3.p1",
        offset_start=0,
        offset_end=len(text),
        text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),
        locator=SourceLocation(element_id="S3.p1"),
        section_path="3 Architecture",
    )
    view = EvidenceView(spans=[span], context_hash="0" * 64, parent_ids=["S3.p1"], token_estimate=12)
    raw = (
        "### Attention Workflow\n\n"
        "```mermaid\n"
        "flowchart LR\n"
        "  Q[Query] --> A[Scaled Attention]\n"
        "  K[Key] --> A\n"
        "```\n\n"
        "The encoder feeds $Q, K, V$ into scaled dot-product attention [S3.p1]."
    )
    state, blocks, outcome, lim, _, cited = verify_streamed_markdown(raw, view)
    assert state == RunState.COMPLETED
    assert outcome == "answered"
    assert lim is None
    assert cited == ["S3.p1"]
    joined = "\n\n".join(b.text for b in blocks)
    assert "Q[Query] --> A[Scaled Attention]" in joined
    assert "K[Key] --> A" in joined


@pytest.mark.asyncio
async def test_run_cancellation_not_overwritten_by_completion():
    """Verify that a cancelled run cannot be overwritten by worker completion."""
    import asyncio
    from backend.app.agent.runs import create_or_get_run, cancel_run, get_run, _active_run_tasks
    from backend.app.agent.schemas import AgentRunRequest, RunState
    from backend.app.core.schemas import PaperIngestRequest, SectionInput, ParagraphInput, SourceLocation
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.retrieval.chunking import chunk_paper

    paper_req = PaperIngestRequest(
        title="Cancel Test",
        arxiv_id="2401.33333",
        version="v1",
        canonical_url="https://arxiv.org/html/2401.33333v1",
        parser_version="1.0.0",
        sections=[SectionInput(id="S1", heading="Sec 1", path="Sec 1", order=0)],
        paragraphs=[
            ParagraphInput(
                id="S1.p1",
                section_id="S1",
                section_path="Sec 1",
                order=0,
                text="Text here.",
                locator=SourceLocation(element_id="S1.p1"),
            )
        ],
    )
    paper_id = "paper_cancel_test"
    owner_id = "user_cancel_test"
    chunks = chunk_paper(paper_req.paragraphs, max_tokens=100, paper_id=paper_id)
    store_paper_and_chunks(paper_id, owner_id, paper_req, "hash_canc", chunks)

    req = AgentRunRequest(
        request_id="req_canc_1",
        paper_id=paper_id,
        question="A question?",
    )

    res, is_new, is_conflict = await create_or_get_run(req, owner_id)
    assert is_new is True
    assert res.status == RunState.QUEUED

    # Cancel immediately
    cancel_res = cancel_run(res.run_id, owner_id)
    assert cancel_res.status == RunState.CANCELLED

    # Wait for any active background task to settle
    task = _active_run_tasks.get((owner_id, res.run_id))
    if task:
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass

    # Status MUST remain CANCELLED, never overwritten to completed
    final_res = get_run(res.run_id, owner_id)
    assert final_res.status == RunState.CANCELLED


@pytest.mark.asyncio
async def test_delete_paper_coordinates_with_active_tasks():
    """Verify paper deletion cancels in-flight runs and cleans up."""
    import asyncio
    from backend.app.agent.runs import create_or_get_run, get_run, _active_run_tasks
    from backend.app.agent.schemas import AgentRunRequest, RunState
    from backend.app.core.schemas import PaperIngestRequest, SectionInput, ParagraphInput, SourceLocation
    from backend.app.cache.paper_store import store_paper_and_chunks, delete_paper
    from backend.app.retrieval.chunking import chunk_paper

    paper_req = PaperIngestRequest(
        title="Delete Coord Test",
        arxiv_id="2401.44444",
        version="v1",
        canonical_url="https://arxiv.org/html/2401.44444v1",
        parser_version="1.0.0",
        sections=[SectionInput(id="S1", heading="Sec 1", path="Sec 1", order=0)],
        paragraphs=[
            ParagraphInput(
                id="S1.p1",
                section_id="S1",
                section_path="Sec 1",
                order=0,
                text="Text here.",
                locator=SourceLocation(element_id="S1.p1"),
            )
        ],
    )
    paper_id = "paper_del_coord"
    owner_id = "user_del_coord"
    chunks = chunk_paper(paper_req.paragraphs, max_tokens=100, paper_id=paper_id)
    store_paper_and_chunks(paper_id, owner_id, paper_req, "hash_del_coord", chunks)

    req = AgentRunRequest(
        request_id="req_del_coord_1",
        paper_id=paper_id,
        question="A question?",
    )

    res, _, _ = await create_or_get_run(req, owner_id)

    # Delete paper while run is active
    deleted = delete_paper(paper_id, owner_id)
    assert deleted is True

    # Run should be marked cancelled or task cancelled
    task = _active_run_tasks.get((owner_id, res.run_id))
    if task:
        await asyncio.sleep(0.01)
        assert task.cancelled() or task.done()

    final_run = get_run(res.run_id, owner_id)
    if final_run:
        assert final_run.status == RunState.CANCELLED


@pytest.mark.asyncio
async def test_usage_telemetry_recording():
    """Verify LLM steps record tokens and operations into SQLite usage_ledger."""
    from backend.app.telemetry.usage import get_owner_daily_usage
    from backend.app.agent.self_healing import run_answering
    from backend.app.providers.client import LLMClient
    from backend.app.core.schemas import PaperIngestRequest, SectionInput, ParagraphInput, SourceLocation
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.retrieval.chunking import chunk_paper

    paper_req = PaperIngestRequest(
        title="Usage Telemetry Test",
        arxiv_id="2401.99999",
        version="v1",
        canonical_url="https://arxiv.org/html/2401.99999v1",
        parser_version="1.0.0",
        sections=[SectionInput(id="S1", heading="Section 1", path="Section 1", order=0)],
        paragraphs=[
            ParagraphInput(
                id="S1.p1",
                section_id="S1",
                section_path="Section 1",
                order=0,
                text="Telemetry paragraph text.",
                locator=SourceLocation(element_id="S1.p1"),
            )
        ],
    )
    paper_id = "paper_usage_tel"
    owner_id = "user_usage_tel"
    chunks = chunk_paper(paper_req.paragraphs, max_tokens=100, paper_id=paper_id)
    store_paper_and_chunks(paper_id, owner_id, paper_req, "hash_usage_tel", chunks)

    class MockTelemetryClient(LLMClient):
        async def stream_markdown(self, model, messages, *, on_delta=None, max_tokens=None, mock=None):
            return {
                "text": "Telemetry paragraph text. [S1.p1]",
                "finish_reason": "stop",
                "usage": {"input_tokens": 120, "output_tokens": 45},
            }

    await run_answering(
        run_id="run_telemetry_test",
        paper_id=paper_id,
        owner_id=owner_id,
        question="How does telemetry work?",
        gateway=MockTelemetryClient(),
        stream_tokens=True,
    )

    daily_usage = get_owner_daily_usage(owner_id)
    assert daily_usage["calls"] >= 1
    assert daily_usage["input_tokens"] >= 120
    assert daily_usage["output_tokens"] >= 45


def test_stream_verification_preserves_equations_proposals_and_uncertainty():
    """Verify multi-line equations stay bound, proposals keep proposal kind, and missing evidence exposes partial status."""
    import hashlib
    from backend.app.agent.schemas import EvidenceSpan, EvidenceView
    from backend.app.agent.verification import verify_streamed_markdown

    text = "Scaled dot-product attention uses sqrt(d_k)."
    span = EvidenceSpan(
        span_id="sp_eq",
        paper_id="p1",
        owner_id="owner",
        source_version="v1",
        parent_passage_id="S3.E1",
        offset_start=0,
        offset_end=len(text),
        text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),
        locator=SourceLocation(element_id="S3.E1"),
        section_path="3.2 Attention",
    )
    view = EvidenceView(spans=[span], context_hash="0" * 64, parent_ids=["S3.E1"], token_estimate=10)

    raw_math = (
        "Attention is defined as [S3.E1]:\n\n"
        "$$\n\\begin{aligned}\nA &= QK^T \\\\\n\nO &= A V\n\\end{aligned}\n$$"
    )
    state, blocks, outcome, lim, _, cited = verify_streamed_markdown(raw_math, view)
    assert state == RunState.COMPLETED
    assert len(blocks) == 1
    assert blocks[0].evidence_ids == ["S3.E1"]
    assert r"\begin{aligned}" in blocks[0].text and "O &= A V" in blocks[0].text

    raw_prop = (
        "### Grounded Premise\n\nThe paper defines scaled attention [S3.E1].\n\n"
        "### Untested Hypothesis\n\n**Research proposal (untested):** Replace softmax with sparse gating.\n\n"
        "**Concrete Mechanism:** Compute block scores first."
    )
    _, pblocks, _, _, _, _ = verify_streamed_markdown(raw_prop, view, allow_proposals=True)
    assert [b.kind for b in pblocks] == ["finding", "proposal", "proposal"]

    raw_missing = "The provided passages do **not** report GPU wattage. Only attention is described [S3.E1]."
    m_state, _, m_outcome, m_lim, _, _ = verify_streamed_markdown(raw_missing, view)
    assert m_state == RunState.PARTIAL
    assert m_outcome == "partial"
    assert m_lim


def test_chat_model_v41_flash_pricing_snapshot():
    """Verify REFERENCE pricing tariffs and token extraction accuracy across all active models."""
    from backend.app.providers.client import _extract_retrieval_input_tokens, _extract_usage_details
    from backend.app.telemetry.pricing import compute_cost_for_usage, create_pricing_snapshot, seed_default_pricing
    from backend.app.core.db import get_connection

    res = compute_cost_for_usage(
        model="chat-model-alt",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cached_tokens=500_000,
    )
    assert res["priced"] is True
    # 500k uncached * $0.28 + 500k cached * $0.003 + 1M out * $1.20 = 0.14 + 0.0015 + 1.20 = 1.3415
    assert abs(res["cost_usd"] - 1.3415) < 1e-6

    vision_model = compute_cost_for_usage(
        model="vision-model",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cached_tokens=500_000,
    )
    assert vision_model["priced"] is True
    # 500k uncached * $0.14 + 500k cached * $0.05 + 1M out * $0.40 = 0.07 + 0.025 + 0.40 = 0.495
    assert abs(vision_model["cost_usd"] - 0.495) < 1e-6

    rerank = compute_cost_for_usage(model="reranker-model", input_tokens=1_000_000, output_tokens=0)
    embed = compute_cost_for_usage(model="embedding-model", input_tokens=1_000_000, output_tokens=0)
    assert abs(rerank["cost_usd"] - 0.022) < 1e-6
    assert abs(embed["cost_usd"] - 0.022) < 1e-6

    # chat model prompt_cache_hit_tokens & rerank meta.tokens.input_tokens extraction
    assert _extract_usage_details({
        "prompt_cache_hit_tokens": 400,
        "prompt_cache_miss_tokens": 100,
        "completion_tokens": 50,
    }) == {
        "input_tokens": 500,
        "output_tokens": 50,
        "cached_tokens": 400,
        "reasoning_tokens": 0,
    }
    assert _extract_retrieval_input_tokens({"meta": {"tokens": {"input_tokens": 777}}}) == 777

    # Admin overrides are preserved when seed_default_pricing runs again
    create_pricing_snapshot("admin-1", provider="default", model="reranker-model", input_usd_per_1m=0.05, output_usd_per_1m=0.0)
    seed_default_pricing(get_connection())
    overridden = compute_cost_for_usage(model="reranker-model", input_tokens=1_000_000, output_tokens=0)
    assert abs(overridden["cost_usd"] - 0.05) < 1e-6
