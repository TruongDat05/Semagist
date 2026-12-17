"""Public pipeline evidence regressions, using isolated data and injected providers."""
from pathlib import Path
import pytest
from backend.app.cache.paper_store import store_paper_and_chunks
from backend.app.core.config import AnsweringConfig, RetrievalConfig, get_settings
from backend.app.core.schemas import PaperIngestRequest, ParagraphInput, SectionInput, SourceLocation
from backend.app.ingest import compute_content_hash
from backend.app.retrieval import evidence_focus
from backend.app.retrieval.chunking import chunk_paper
from backend.app.retrieval.context import pack_evidence
from backend.app.retrieval.hybrid import group_chunks_by_parent, retrieve_hybrid
from backend.app.retrieval.layout_tables import attach_layout_table_span, build_layout_table_span, needs_layout_table


def _ingest_test_paper(paper_id: str, owner_id: str, arxiv_id: str = "1706.03762", version: str = "v7"):
    req = PaperIngestRequest(
        title="Attention Is All You Need",
        arxiv_id=arxiv_id,
        version=version,
        canonical_url=f"https://arxiv.org/abs/{arxiv_id}{version}",
        parser_version="1.0.0",
        sections=[
            SectionInput(id="page_1", heading="Abstract", path="Page 1 / Abstract", order=0),
            SectionInput(id="page_8", heading="Results", path="Page 8 / Results", order=1),
        ],
        paragraphs=[
            ParagraphInput(
                id="p1",
                section_id="page_1",
                section_path="Page 1 / Abstract",
                order=0,
                text="We propose the Transformer, a network architecture based solely on attention mechanisms.",
                locator=SourceLocation(element_id="p1"),
            ),
            ParagraphInput(
                id="p8",
                section_id="page_8",
                section_path="Page 8 / Results",
                order=1,
                text="Table 2 summarizes our WMT 2014 English-to-German and English-to-French BLEU results.",
                locator=SourceLocation(element_id="p8"),
            ),
        ],
    )
    chunks = chunk_paper(req.paragraphs, paper_id=paper_id)
    store_paper_and_chunks(
        paper_id=paper_id,
        owner_id=owner_id,
        paper_req=req,
        content_hash=compute_content_hash(req),
        chunks=chunks,
        lexical_ready=True,
        semantic_ready=False,
    )
    return chunks

async def test_evidence_focus_preserves_contributing_chunks_and_omits_agenthop():
    # Confirm graph_order and \nOptions: stripping were NOT ported
    assert not hasattr(evidence_focus, "graph_order")
    assert not hasattr(evidence_focus, "stem")

    paras = [
        ParagraphInput(id="p_intro", section_id="S1", section_path="1 Introduction", order=0, text="Overview of sequence modeling."),
        ParagraphInput(id="p_rel", section_id="S2", section_path="2 Related Work", order=1, text="Prior work on translation models."),
        ParagraphInput(id="p_bg", section_id="S3", section_path="3 Background", order=2, text="Background on neural networks."),
        ParagraphInput(
            id="p_table",
            section_id="S4",
            section_path="4 Experiments / Results",
            order=3,
            text="Table 2 reports BLEU scores: base 27.3, big 28.4 on EN-DE and 38.1, 41.8 on EN-FR.",
        ),
    ]
    chunks = chunk_paper(paras, paper_id="p_focus")

    class FakeProvider:
        async def get_embeddings(self, texts, prefix="passage: "):
            return [[1.0, 0.0] for _ in texts]

        async def rerank(self, query, docs):
            # Intentionally put p_table last from reranker; evidence_focus should boost it
            return [(idx, float(len(docs) - idx)) for idx in range(len(docs))]

    res = await retrieve_hybrid(
        query="What BLEU results are reported in Table 2?",
        chunks=chunks,
        mode="B4",
        top_k=4,
        paper_id="p_focus",
        retrieval_client=FakeProvider(),
        retrieval_config=RetrievalConfig(enable_evidence_focus=True, rerank_candidates=4),
    )
    assert res.evidence[0].parent_passage_id == "p_table"
    # contributing_chunks and pack_evidence exact-chunk invariant remain 100% intact
    for item in res.evidence:
        assert item.contributing_chunks
    view = pack_evidence(
        res.evidence,
        chunks=chunks,
        paper_id="p_focus",
        owner_id="owner_focus",
        source_version="v1",
        config=AnsweringConfig(),
    )
    assert view.spans[0].parent_passage_id == "p_table"

async def test_layout_table_owner_id_and_source_version_isolation(tmp_path):
    assert needs_layout_table("What BLEU score did Transformer big achieve in Table 2?")
    assert needs_layout_table("Kết quả độ chính xác trong Bảng 2 là bao nhiêu?")
    assert not needs_layout_table("Who are the authors of this paper?")

    chunks_a = _ingest_test_paper("paper_owner_a", "owner_a", arxiv_id="1706.03762", version="v7")
    chunks_b = _ingest_test_paper("paper_owner_b", "owner_b", arxiv_id="1706.03762", version="v7")
    items_a = group_chunks_by_parent([(chunks_a[1], 1.0)], top_k=1)
    items_b = group_chunks_by_parent([(chunks_b[1], 1.0)], top_k=1)

    table_page = (
        "Table 2: The Transformer achieves better BLEU scores than previous state-of-the-art models.\n"
        "Model                   EN-DE BLEU   EN-FR BLEU   FLOPs\n"
        "Transformer (base)        27.3         38.1       3.3e18\n"
        "Transformer (big)         28.4         41.8       2.3e19\n"
    )

    async def fake_loader(arxiv_id: str, *, cache_dir: Path, timeout_seconds: float):
        return ["Page 1 intro text", table_page], "b" * 64

    settings = get_settings().model_copy(deep=True)
    settings.retrieval.pdf_cache_dir = str(tmp_path / "pdf_cache")

    # Foreign owner CANNOT build a layout table span for owner_a's paper
    denied = await build_layout_table_span(
        question="What BLEU score did Transformer big get in Table 2?",
        items=items_a,
        chunks=chunks_a,
        paper_id="paper_owner_a",
        owner_id="owner_b",
        source_version="v7",
        settings=settings,
        pdf_pages_loader=fake_loader,
    )
    assert denied is None

    # Authorized owners get isolated spans bound to their own owner_id & distinct span_ids
    span_a = await build_layout_table_span(
        question="What BLEU score did Transformer big get in Table 2?",
        items=items_a,
        chunks=chunks_a,
        paper_id="paper_owner_a",
        owner_id="owner_a",
        source_version="v7",
        settings=settings,
        pdf_pages_loader=fake_loader,
    )
    span_b = await build_layout_table_span(
        question="What BLEU score did Transformer big get in Table 2?",
        items=items_b,
        chunks=chunks_b,
        paper_id="paper_owner_b",
        owner_id="owner_b",
        source_version="v7",
        settings=settings,
        pdf_pages_loader=fake_loader,
    )
    assert span_a is not None and span_b is not None
    assert span_a.owner_id == "owner_a" and span_b.owner_id == "owner_b"
    assert span_a.source_version == "v7"
    assert span_a.span_id != span_b.span_id
    assert "28.4" in span_a.text and "41.8" in span_a.text

    # pack_evidence() exact-chunk invariant stays strict; attach_layout_table_span enforces owner/version
    paper_view_a = pack_evidence(
        items_a,
        chunks=chunks_a,
        paper_id="paper_owner_a",
        owner_id="owner_a",
        source_version="v7",
        config=AnsweringConfig(),
    )
    attached = attach_layout_table_span(
        paper_view_a,
        span_a,
        paper_id="paper_owner_a",
        owner_id="owner_a",
        source_version="v7",
        config=AnsweringConfig(),
    )
    assert attached.spans[0].span_id == span_a.span_id

    # Cross-owner or cross-version attachment is strictly rejected
    with pytest.raises(ValueError, match="Evidence scope/version mismatch"):
        attach_layout_table_span(
            paper_view_a,
            span_b,
            paper_id="paper_owner_a",
            owner_id="owner_a",
            source_version="v7",
            config=AnsweringConfig(),
        )
    with pytest.raises(ValueError, match="Evidence scope/version mismatch"):
        attach_layout_table_span(
            paper_view_a,
            span_a.model_copy(update={"source_version": "v8"}),
            paper_id="paper_owner_a",
            owner_id="owner_a",
            source_version="v7",
            config=AnsweringConfig(),
        )

async def test_layout_rejects_stale_edition_and_finds_second_caption():
    chunks = _ingest_test_paper("edition", "alice")
    calls = []

    async def load(identifier, **kw):
        calls.append(identifier)
        return ["Table 2: Overview\nTable 3: Results\n1 2 3 4 5 6 7"], "f" * 64

    args = dict(question="See Table 3", items=[], chunks=chunks, paper_id="edition",
                owner_id="alice", pdf_pages_loader=load)
    assert await build_layout_table_span(source_version="v6", **args) is None
    assert not calls
    span = await build_layout_table_span(source_version="v7", **args)
    assert calls == ["1706.03762v7"]
    assert span.parent_passage_id == "layout_p1_t3"

@pytest.mark.parametrize("enabled", [True, False])
async def test_faceted_rescue_keeps_exact_later_chunk(enabled):
    paragraphs = [ParagraphInput(id=f"p{i}", section_id="S", section_path="Background",
                                 order=i, text="baseline material on a general topic") for i in range(5)]
    chunks = chunk_paper(paragraphs, paper_id="doc")
    table = chunks[-1].model_copy(update={"passage_id": "late", "text": "Table 3 accuracy 95.0 81.5 39.3"})
    chunks.append(table)
    sent = []

    class Provider:
        async def get_embeddings(self, texts, **kw):
            return [[1.0, 0.0] for _ in texts]

        async def rerank(self, query, docs):
            sent.extend(docs)
            return [(i, 1.0) for i in range(len(docs))]

    result = await retrieve_hybrid(
        query="baseline", facets=("baseline",), rerank_query="Table 3 accuracy", chunks=chunks,
        mode="B4", paper_id="doc", top_k=4, retrieval_client=Provider(),
        retrieval_config=RetrievalConfig(enable_evidence_focus=enabled, rerank_candidates=4),
    )
    assert (table.text in sent) is enabled
    assert ("late" in result.candidate_passage_ids) is enabled


def test_coverage_review_requires_every_request_and_its_cited_source():
    import json
    from types import SimpleNamespace
    from backend.app.agent.coverage import validate_coverage
    question = 'What changed? Why?'
    blocks = [SimpleNamespace(text="The gap is inconclusive.", evidence_ids=["p1"])]
    view = SimpleNamespace(spans=[SimpleNamespace(parent_passage_id="p1", text="The interval includes zero.")])
    result = dict(missing=[], errors=[], limitation="a0.0", parts=[
        dict(request=q, answer="a0.0", source="s0.0", reason="interval crosses zero") for q in ("q0", "q1")
    ])
    assert validate_coverage(json.dumps(result), question, blocks, view)
    for change in (dict(missing=["cost"]), dict(errors=["wrong unit"]), dict(parts=result["parts"][:1])):
        assert not validate_coverage(json.dumps({**result, **change}), question, blocks, view)
    result["parts"][0]["source"] = "s9.9"
    assert not validate_coverage(json.dumps(result), question, blocks, view)


@pytest.mark.parametrize('endpoint,key', [('', ''), ('https://decision.test/v1', ''), ('', 'test-key')])
async def test_optional_decider_requires_endpoint_and_key(endpoint, key, monkeypatch):
    from types import SimpleNamespace
    from backend.app.agent import decision
    from backend.app.core.config import settings_context

    settings = get_settings().model_copy(deep=True)
    settings.mock_providers = False
    settings.models.decision = 'decision-model'
    settings.decision_api_url = endpoint
    settings.decision_api_key = key

    def unexpected_client():
        pytest.fail('An incompletely configured decision provider must not be instantiated')

    monkeypatch.setattr(decision, 'DecisionClient', unexpected_client)
    with settings_context(settings):
        assert await decision.orchestrate_with_decider(
            SimpleNamespace(question='Explain the mechanism.'), 'Paper', 'Abstract',
            owner_id='owner', run_id='run',
        ) == (None, None)
        assert await decision.decide_normal_recovery(
            'Explain the mechanism.', 'Draft', 'Missing protocol', unused_count=4,
            owner_id='owner', run_id='run',
        ) == (False, '')


async def test_decider_recovery_threshold_preserves_missing_detail():
    from backend.app.agent.decision import decide_normal_recovery
    from backend.app.core.config import settings_context

    class Decider:
        async def decide(self, **kwargs):
            assert kwargs['purpose'] == 'normal_recovery'
            assert kwargs['state']['unused_passages_available'] == 4
            return {'needs_additional_retrieval': self.score}

    settings = get_settings().model_copy(deep=True)
    settings.mock_providers = False
    settings.models.decision = 'decision-model'
    client = Decider()
    with settings_context(settings):
        for score, expected in ((0.82, True), (0.25, False)):
            client.score = score
            recover, query = await decide_normal_recovery(
                'Explain the method.', 'Draft', 'Missing evaluation protocol', unused_count=4,
                owner_id='owner', run_id='run', client=client,
            )
            assert recover is expected
            assert ('Missing evaluation protocol' in query) is expected
            assert client.owner_id == 'owner' and client.run_id == 'run'
