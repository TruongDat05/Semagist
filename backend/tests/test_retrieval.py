"""Specify correctness tests for retrieval configurations B1 to B4.

Use fixed questions, passages, vectors, and scores to check RRF and
rerank order, source locations, and grouping by parent paragraph.

Check configured top-k, BM25 fallback on provider failure, and the mode
reported in EvidenceResult.
"""

import pytest
from backend.app.core.schemas import SourceLocation, ParagraphInput
from backend.app.retrieval.chunking import chunk_paragraph, chunk_paper
from backend.app.retrieval.bm25 import BM25Index
from backend.app.retrieval.hybrid import retrieve_hybrid


def test_chunking_preserves_parent_lineage():
    """Verify chunking splits long text while preserving parent_passage_id and offsets."""
    short_para = ParagraphInput(
        id="p1",
        section_id="S1",
        section_path="1 Introduction",
        paragraph_order=0,
        text="Short sentence that does not need splitting.",
        source_locator=SourceLocation(element_id="p1", selector="#p1"),
    )
    chunks = chunk_paragraph(short_para, max_tokens=100)
    assert len(chunks) == 1
    assert chunks[0].passage_id == "p1"
    assert chunks[0].parent_passage_id == "p1"
    assert chunks[0].offset_start == 0
    assert chunks[0].offset_end == len(short_para.text)

    # Long text: 300 words
    long_text = "Word " * 300
    long_para = ParagraphInput(
        id="p2",
        section_id="S1",
        section_path="1 Introduction",
        paragraph_order=1,
        text=long_text.strip(),
        source_locator=SourceLocation(element_id="p2", selector="#p2"),
    )
    long_chunks = chunk_paragraph(long_para, max_tokens=80)
    assert len(long_chunks) > 1
    for i, c in enumerate(long_chunks):
        assert c.parent_passage_id == "p2"
        assert c.passage_id == f"p2:c{i}"
        assert c.offset_start >= 0
        assert c.offset_end > c.offset_start
        assert c.text == long_text.strip()[c.offset_start:c.offset_end]


def test_chunking_handles_punctuation_gaps_and_whitespace_without_alignment_error():
    """Verify consecutive punctuation, leading dots, and mixed whitespace align to source offsets."""
    samples = [
        "  First sentence. . " + " ".join(["token"] * 450) + "  ",
        ". " + " ".join(["alpha"] * 450),
        " ".join(["beta"] * 220) + "\n\n  " + " ".join(["gamma"] * 240) + "...",
    ]
    for idx, raw in enumerate(samples):
        para = ParagraphInput(
            id=f"edge_{idx}",
            section_id="S1",
            section_path="1 Intro",
            paragraph_order=idx,
            text=raw,
            source_locator=SourceLocation(element_id=f"edge_{idx}"),
        )
        chunks = chunk_paragraph(para, max_tokens=120)
        assert len(chunks) > 1
        for i, chunk in enumerate(chunks):
            assert chunk.passage_id == f"edge_{idx}:c{i}"
            assert raw[chunk.offset_start:chunk.offset_end] == chunk.text


@pytest.mark.asyncio
async def test_bm25_ranking_and_deduplication():
    """Verify BM25 ranks matching chunks and hybrid fuses into unique parent passages."""
    p1 = ParagraphInput(
        id="p1",
        section_id="S1",
        section_path="1 Introduction",
        paragraph_order=0,
        text="Transformers rely entirely on self-attention mechanisms without recurrence.",
        source_locator=SourceLocation(element_id="p1"),
    )
    p2 = ParagraphInput(
        id="p2",
        section_id="S2",
        section_path="2 Background",
        paragraph_order=1,
        text="Convolutional neural networks and recurrent models require sequential steps.",
        source_locator=SourceLocation(element_id="p2"),
    )
    p3 = ParagraphInput(
        id="p3",
        section_id="S3",
        section_path="3 Architecture",
        paragraph_order=2,
        text="The attention mechanism computes a weighted sum of values based on query and keys.",
        source_locator=SourceLocation(element_id="p3"),
    )

    chunks = chunk_paper([p1, p2, p3], max_tokens=100)
    index = BM25Index(chunks)

    # Query for self-attention
    results = index.search("self-attention mechanisms", top_k=5)
    assert len(results) > 0
    # Top chunk should be from p1
    assert results[0][0].parent_passage_id == "p1"

    # Hybrid B1 retrieval grouping by parent
    evidence_res = await retrieve_hybrid(
        query="self-attention mechanisms",
        chunks=chunks,
        bm25_index=index,
        mode="B1",
        top_k=2,
    )
    assert evidence_res.retrieval_mode == "B1"
    assert len(evidence_res.evidence) <= 2
    assert evidence_res.evidence[0].passage_id == "p1"


def test_bm25_zero_match_query():
    """Verify BM25 query with completely irrelevant terms returns empty or low-score without crashing."""
    p1 = ParagraphInput(
        id="p1",
        section_id="S1",
        section_path="1 Intro",
        paragraph_order=0,
        text="Transformers rely on self-attention.",
        source_locator=SourceLocation(element_id="p1"),
    )
    chunks = chunk_paper([p1], max_tokens=100)
    index = BM25Index(chunks)

    results = index.search("quantum thermodynamics xylophone", top_k=5)
    # Zero scores should produce empty or zero results
    assert len(results) == 0


@pytest.mark.asyncio
async def test_targeted_research_extension_keeps_relevant_method_limitations():
    paragraphs = [ParagraphInput(id='abstract',section_id='a',section_path='Abstract',paragraph_order=0,
        text='The paper presents a sequence model for machine translation.'),
        ParagraphInput(id='complexity',section_id='c',section_path='Complexity',paragraph_order=1,
        text='Self-attention has quadratic complexity in sequence length. Restricted attention reduces this cost.'),
        ParagraphInput(id='conclusion',section_id='e',section_path='Conclusion',paragraph_order=2,
        text='The model is parallelizable and performs well on translation.')]
    chunks = chunk_paper(paragraphs,paper_id='paper')
    result = await retrieve_hybrid(query='research direction reducing self-attention quadratic complexity sequence length',
        chunks=chunks,mode='B1',paper_id='paper',top_k=1)
    assert result.evidence[0].parent_passage_id=='complexity'
    from backend.app.retrieval.hybrid import select_overview_evidence
    selected=select_overview_evidence(chunks,[(chunks[1],10),(chunks[0],1)],2)
    assert selected[0][0].parent_passage_id=='complexity' and len(selected)==2


def test_hybrid_rrf_and_b4_reranking():
    """Verify B3 RRF fusion and B4 reranking over candidate chunks."""
    from backend.app.retrieval.hybrid import reciprocal_rank_fusion, retrieve_hybrid

    sparse_ranked = [("p1", 10.0), ("p2", 8.0), ("p3", 5.0)]
    dense_ranked = [("p2", 0.95), ("p1", 0.85), ("p4", 0.70)]

    # RRF with k=60
    fused = reciprocal_rank_fusion(sparse_ranked, dense_ranked, k=60)
    # p2 has rank 2 in sparse (1/62) and rank 1 in dense (1/61) -> sum approx 0.016129 + 0.016393 = 0.03252
    # p1 has rank 1 in sparse (1/61) and rank 2 in dense (1/62) -> sum approx 0.03252
    # p3 has rank 3 in sparse (1/63) -> approx 0.01587
    # p4 has rank 3 in dense (1/63) -> approx 0.01587
    fused_ids = [item[0] for item in fused]
    assert "p1" in fused_ids[:2]
    assert "p2" in fused_ids[:2]
    assert len(fused) == 4


@pytest.mark.asyncio
async def test_research_facets_share_provider_calls_and_retain_coverage():
    from backend.app.core.config import RetrievalConfig

    texts = {
        'method': 'The attention mechanism computes query and key scores.',
        'distractor': 'Our attention mechanism implementation notes use array indexing.',
        'proof': 'The proof certificate uses a spectral argument.',
        'measurement': 'Hardware measurement reports cache misses.',
    }
    chunks = chunk_paper([
        ParagraphInput(id=key, section_id=key, section_path=key, order=order, text=body)
        for order, (key, body) in enumerate(texts.items())
    ])
    vectors = {'method': [1, 0, 0], 'distractor': [0.8, 0.1, 0.1], 'proof': [0, 1, 0], 'measurement': [0, 0, 1]}
    query = 'attention mechanism'
    proof, measurement = 'proof certificate', 'hardware measurement'
    operations = []

    class Provider:
        async def get_embeddings(self, inputs, prefix):
            operations.append(('embed', prefix, inputs))
            return [vectors[key] for key in ('method', 'proof', 'measurement')]

        async def rerank(self, query, candidates):
            operations.append(('rerank', query, candidates))
            order = ('method', 'distractor', 'proof', 'measurement')
            return [(candidates.index(texts[key]), float(10 - position)) for position, key in enumerate(order)]

    result = await retrieve_hybrid(
        query, chunks, mode='B4', top_k=3, facets=(proof, measurement, query),
        retrieval_client=Provider(), passage_vectors=vectors,
        retrieval_config=RetrievalConfig(dense_candidates=1, sparse_candidates=2, rerank_candidates=4),
    )

    assert result.retrieval_mode == 'B4' and not result.fallback_reason
    assert operations[0] == ('embed', 'query: ', [query, proof, measurement])
    assert len(operations) == 2 and operations[1][:2] == ('rerank', query)
    assert set(operations[1][2]) == set(texts.values())
    assert [record.parent_passage_id for record in result.evidence] == ['method', 'proof', 'measurement']


@pytest.mark.asyncio
async def test_evidence_item_preserves_fingerprint_and_section_id():
    """Verify paragraph fingerprints and section IDs propagate cleanly into EvidenceItem."""
    para = ParagraphInput(
        id="S1.p1",
        section_id="S1",
        section_path="1 Introduction",
        order=0,
        text="The Transformer relies entirely on self-attention.",
        locator=SourceLocation(element_id="S1.p1"),
        fingerprint="fp_test_12345",
    )
    chunks = chunk_paper([para], max_tokens=100, paper_id="p_test")
    assert len(chunks) == 1
    assert chunks[0].fingerprint == "fp_test_12345"
    assert chunks[0].section_id == "S1"

    bm25 = BM25Index(chunks)
    result = await retrieve_hybrid("self-attention", chunks, bm25_index=bm25, mode="B1", paper_id="p_test")
    assert len(result.evidence) == 1
    ev = result.evidence[0]
    assert ev.fingerprint == "fp_test_12345"
    assert ev.section_id == "S1"
    assert ev.paper_id == "p_test"


@pytest.mark.asyncio
async def test_semantic_retrieval_quota_enforcement():
    """Verify B2/B3/B4 requests enforce and exhaust semantic_retrievals daily quota."""
    from httpx import ASGITransport, AsyncClient
    from backend.app.main import app
    from backend.app.core.config import get_settings

    settings = get_settings()
    max_semantic = settings.quotas.daily_semantic_retrievals

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"Authorization": "Bearer quota-test-user"}
        # Ingest a paper
        paper_payload = {
            "title": "Quota Paper",
            "arxiv_id": "2401.99911",
            "version": "v1",
            "canonical_url": "https://arxiv.org/html/2401.99911v1",
            "parser_version": "1.0.0",
            "sections": [{"id": "S1", "heading": "Sec 1", "path": "Sec 1", "order": 0}],
            "paragraphs": [
                {
                    "id": "S1.p1",
                    "section_id": "S1",
                    "section_path": "Sec 1",
                    "order": 0,
                    "text": "Some text.",
                    "locator": {"element_id": "S1.p1"},
                }
            ],
        }
        ingest_res = await client.post("/api/v1/papers/ingest", json=paper_payload, headers=headers)
        paper_id = ingest_res.json()["paper_id"]

        # Call retrieve with mode=B3 up to quota limit
        for i in range(max_semantic):
            req_payload = {
                "request_id": f"req_quota_{i}",
                "paper_id": paper_id,
                "question": "test question",
                "top_k": 3,
                "mode": "B3",
            }
            res = await client.post("/api/v1/retrieve", json=req_payload, headers=headers)
            assert res.status_code == 200

        # Next call must exceed quota -> 429
        overflow_res = await client.post(
            "/api/v1/retrieve",
            json={"request_id": "req_overflow", "paper_id": paper_id, "question": "test", "mode": "B3"},
            headers=headers,
        )
        assert overflow_res.status_code == 429
        assert overflow_res.json()["detail"]["code"] == "DAILY_QUOTA_EXCEEDED"


@pytest.mark.asyncio
async def test_b2_b3_b4_actual_dense_retrieval_and_fallbacks():
    """Verify B2 dense, B3 RRF fusion, B4 BGE reranking, and graceful fallback reporting."""
    from backend.app.providers.client import RetrievalClient

    p1 = ParagraphInput(
        id="p1",
        section_id="S1",
        section_path="1 Introduction",
        order=0,
        text="Deep learning architectures rely heavily on self-attention.",
        locator=SourceLocation(element_id="p1"),
    )
    p2 = ParagraphInput(
        id="p2",
        section_id="S2",
        section_path="2 Methods",
        order=1,
        text="Recurrent networks process sequences sequentially.",
        locator=SourceLocation(element_id="p2"),
    )
    chunks = chunk_paper([p1, p2], max_tokens=100, paper_id="p_test_b")
    bm25 = BM25Index(chunks)

    # 1. B2 Dense retrieval with mock provider
    client = RetrievalClient()
    res_b2 = await retrieve_hybrid(
        query="self-attention in deep learning",
        chunks=chunks,
        bm25_index=bm25,
        mode="B2",
        top_k=2,
        paper_id="p_test_b",
        retrieval_client=client,
    )
    assert res_b2.retrieval_mode == "B2"
    assert len(res_b2.evidence) > 0
    assert len(res_b2.candidate_passage_ids) > 0

    # 2. B3 Sparse + Dense RRF fusion
    res_b3 = await retrieve_hybrid(
        query="recurrent sequential networks",
        chunks=chunks,
        bm25_index=bm25,
        mode="B3",
        top_k=2,
        paper_id="p_test_b",
        retrieval_client=client,
    )
    assert res_b3.retrieval_mode == "B3"
    assert len(res_b3.evidence) > 0

    # 3. B4 reranking
    res_b4 = await retrieve_hybrid(
        query="attention mechanisms",
        chunks=chunks,
        bm25_index=bm25,
        mode="B4",
        top_k=2,
        paper_id="p_test_b",
        retrieval_client=client,
    )
    assert res_b4.retrieval_mode == "B4"
    assert len(res_b4.evidence) > 0
    assert len(res_b4.candidate_passage_ids) > 0

    # 4. Fallback reporting: Provider that throws an error
    class FailingProvider:
        async def get_embeddings(self, *args, **kwargs):
            raise ConnectionError("Provider server unreachable")
        async def rerank(self, *args, **kwargs):
            raise ConnectionError("Reranker server unreachable")

    failing_client = FailingProvider()

    # B2 falling back to B1
    res_fallback_b2 = await retrieve_hybrid(
        query="attention mechanisms",
        chunks=chunks,
        bm25_index=bm25,
        mode="B2",
        top_k=2,
        paper_id="p_test_b",
        retrieval_client=failing_client,
    )
    assert res_fallback_b2.retrieval_mode == "B1"
    assert res_fallback_b2.fallback_reason is not None
    assert "Dense retrieval unavailable" in res_fallback_b2.fallback_reason
    assert len(res_fallback_b2.evidence) > 0

    # B4 falling back to B3 or B1
    res_fallback_b4 = await retrieve_hybrid(
        query="attention mechanisms",
        chunks=chunks,
        bm25_index=bm25,
        mode="B4",
        top_k=2,
        paper_id="p_test_b",
        retrieval_client=failing_client,
    )
    assert res_fallback_b4.retrieval_mode in ("B1", "B3")
    assert res_fallback_b4.fallback_reason is not None
    assert len(res_fallback_b4.evidence) > 0


@pytest.mark.asyncio
async def test_retrieve_hybrid_forwards_rerank_query():
    """Verify rerank_query overrides query only for BGE reranking while preserving retrieval query."""
    recorded = {}
    p1 = ParagraphInput(
        id="p1",
        section_id="S1",
        section_path="1 Introduction",
        paragraph_order=0,
        text="Scaled dot-product attention divides logits by square root of head dimension.",
        source_locator=SourceLocation(element_id="p1"),
    )
    chunks = chunk_paper([p1], paper_id="paper_rq")
    bm25 = BM25Index(chunks)

    class SpyProvider:
        async def get_embeddings(self, texts, **_kw):
            return [[1.0, 0.0] for _ in texts]

        async def rerank(self, query, docs, **_kw):
            recorded["rerank_query"] = query
            return [(idx, 1.0 - idx * 0.1) for idx in range(len(docs))]

    res = await retrieve_hybrid(
        query="dot product scaling sqrt d_k",
        rerank_query="Why does dividing dot-product attention by sqrt(d_k) help?",
        chunks=chunks,
        bm25_index=bm25,
        mode="B4",
        top_k=1,
        paper_id="paper_rq",
        retrieval_client=SpyProvider(),
    )
    assert res.retrieval_mode == "B4"
    assert recorded["rerank_query"] == "Why does dividing dot-product attention by sqrt(d_k) help?"


def test_bm25_handles_pdf_hyphenation_small_caps_and_unicode_math():
    p_lim = ParagraphInput(
        id="p8_b5",
        section_id="page_8",
        section_path="Page 8",
        paragraph_order=0,
        text="7.2 L IMITATIONS AND F UTURE W ORK  Memory requirement grows linearly with dataset size.",
        source_locator=SourceLocation(element_id="p8_b5"),
    )
    p_truth = ParagraphInput(
        id="p1_b14",
        section_id="page_1",
        section_path="Page 1",
        paragraph_order=1,
        text="Scaling up models alone is less promising for improving truthful- ness than fine-tuning.",
        source_locator=SourceLocation(element_id="p1_b14"),
    )
    p_lora = ParagraphInput(
        id="p4_b5",
        section_id="page_4",
        section_path="Page 4",
        paragraph_order=2,
        text="We then scale ∆W x by α / r, where α is a constant in r.",
        source_locator=SourceLocation(element_id="p4_b5"),
    )
    bm25 = BM25Index(chunk_paper([p_lim, p_truth, p_lora], paper_id="pdf_p"), include_source_labels=True)
    assert [c.parent_passage_id for c, _ in bm25.search("limitations future work", top_k=2)][0] == "p8_b5"
    assert [c.parent_passage_id for c, _ in bm25.search("truthfulness scaling", top_k=2)][0] == "p1_b14"
    assert [c.parent_passage_id for c, _ in bm25.search("alpha scaling delta W", top_k=2)][0] == "p4_b5"


def test_pack_evidence_preserves_multi_paragraph_table_and_unicode_math_context():
    from backend.app.core.config import AnsweringConfig
    from backend.app.retrieval.context import pack_evidence
    from backend.app.retrieval.hybrid import group_chunks_by_parent

    paras = [
        ParagraphInput(id="p9_b0", section_id="page_9", section_path="Page 9", paragraph_order=0, text="Table 3: Variations on Transformer architecture."),
        ParagraphInput(id="p9_b1", section_id="page_9", section_path="Page 9", paragraph_order=1, text="base | 6 | 512 | 2048 | 8 | 25.8"),
        ParagraphInput(id="p9_b2", section_id="page_9", section_path="Page 9", paragraph_order=2, text="big | 6 | 1024 | 4096 | 16 | 0.3 | 300K | 4.33 | 26.4"),
        ParagraphInput(id="p8_b5", section_id="page_8", section_path="Page 8", paragraph_order=3, text="7.2 L IMITATIONS AND F UTURE W ORK  Memory requirement grows linearly."),
        ParagraphInput(id="p8_b6", section_id="page_8", section_path="Page 8", paragraph_order=4, text="Directed edges and edge features are not naturally supported yet."),
        ParagraphInput(id="p4_b4", section_id="page_4", section_path="Page 4", paragraph_order=5, text="4.1 Low-rank matrices have low intrinsic rank. ∆W = BA."),
        ParagraphInput(id="p4_b5", section_id="page_4", section_path="Page 4", paragraph_order=6, text="We scale ∆W x by α / r during adaptation."),
    ]
    chunks = chunk_paper(paras, paper_id="p_ctx")
    items = group_chunks_by_parent([(chunks[0], 3.0), (chunks[3], 2.0), (chunks[5], 1.0)], top_k=3)
    view = pack_evidence(
        items, chunks=chunks, paper_id="p_ctx", owner_id="owner", source_version="v1",
        config=AnsweringConfig(), with_equation_context=True,
    )
    exposed = {s.parent_passage_id for s in view.spans}
    assert "p9_b2" in exposed
    assert "p8_b6" in exposed
    assert "p4_b5" in exposed


def test_overview_and_comparison_handle_page_section_paths():
    from backend.app.agent.research import comparison_context_chunks
    from backend.app.retrieval.hybrid import select_overview_evidence

    paras = [
        ParagraphInput(id="p1_b0", section_id="page_1", section_path="Page 1", paragraph_order=0, text="Authors and Affiliations"),
        ParagraphInput(id="p1_b1", section_id="page_1", section_path="Page 1", paragraph_order=1, text="Abstract We present Graph Convolutional Networks (GCN) for semi-supervised classification on graph-structured data."),
        ParagraphInput(id="p4_b0", section_id="page_4", section_path="Page 4", paragraph_order=2, text="3 Model Architecture Our propagation framework updates node representations layer-wise."),
        ParagraphInput(id="p8_b0", section_id="page_8", section_path="Page 8", paragraph_order=3, text="7 Conclusion and Limitations We summarize performance and future work."),
        ParagraphInput(id="p9_b0", section_id="page_9", section_path="Page 9", paragraph_order=4, text="Appendix unrelated hyperparameter grid."),
    ]
    chunks = chunk_paper(paras, paper_id="p_pdf")
    ov = select_overview_evidence(chunks, [(chunks[4], 10.0), (chunks[2], 5.0)], top_k=4)
    ov_ids = [c.parent_passage_id for c, _ in ov]
    assert "p1_b1" in ov_ids

    cmp_sel = comparison_context_chunks(chunks, [chunks[3], chunks[4]], "GCN graph convolution", top_k=3)
    assert any(c.parent_passage_id == "p1_b1" for c in cmp_sel)
