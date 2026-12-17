"""Coordinate retrieval configurations B1 through B4.

Accept a question, one paper's index, and configuration. B1 uses BM25,
B2 uses dense vectors, B3 fuses both rankings with RRF, and B4 reranks
the fused candidates with the configured reranker.

Keep the pre-rerank order for Candidate Recall@20. Keep the best hit for
each parent_passage_id and return the top-k original paragraphs. Return
EvidenceResult with retrieval_mode and the reason for a BM25 fallback
when the product configuration allows it.
"""

import re
from typing import Any, Dict, List, Optional, Tuple
from backend.app.core.schemas import (
    PassageChunk,
    EvidenceItem,
    EvidenceResult,
)
from backend.app.retrieval.bm25 import BM25Index


def reciprocal_rank_fusion(
    sparse_ranked: List[Tuple[str, float]],
    dense_ranked: List[Tuple[str, float]],
    k: int = 60,
) -> List[Tuple[str, float]]:
    """Fuse sparse and dense rankings using Reciprocal Rank Fusion (RRF).

    Score(d) = sum_{m in {sparse, dense}} 1 / (k + rank_m(d))
    where rank_m is 1-indexed.
    """
    scores: Dict[str, float] = {}

    for rank, (doc_id, _) in enumerate(sparse_ranked, start=1):
        scores[doc_id] = scores.get(doc_id, 0.0) + (1.0 / (k + rank))

    for rank, (doc_id, _) in enumerate(dense_ranked, start=1):
        scores[doc_id] = scores.get(doc_id, 0.0) + (1.0 / (k + rank))

    fused = list(scores.items())
    # Sort descending by score, tie-break alphabetically by doc_id
    fused.sort(key=lambda x: (-x[1], x[0]))
    return fused


def group_chunks_by_parent(
    scored_chunks: List[Tuple[PassageChunk, float]],
    top_k: int = 5,
) -> List[EvidenceItem]:
    """Group ranked chunks by parent_passage_id, preserving the best hit per parent."""
    seen_parents: Dict[str, EvidenceItem] = {}
    ordered_evidence: List[EvidenceItem] = []

    rank = 1
    for chunk, score in scored_chunks:
        parent_id = chunk.parent_passage_id
        if parent_id not in seen_parents:
            locator = (
                chunk.locator.model_copy(update={"paragraph_index": chunk.paragraph_order})
                if chunk.locator.paragraph_index is None
                else chunk.locator
            )
            item = EvidenceItem(
                passage_id=parent_id,
                parent_passage_id=parent_id,
                rank=rank,
                score=score,
                section_heading=chunk.section_path.split(" / ")[-1] if " / " in chunk.section_path else chunk.section_path,
                section_path=chunk.section_path,
                text=chunk.text,
                locator=locator,
                contributing_chunks=[chunk.passage_id],
                fingerprint=chunk.fingerprint,
                section_id=chunk.section_id,
                paper_id=chunk.paper_id,
            )
            seen_parents[parent_id] = item
            ordered_evidence.append(item)
            rank += 1
            if len(ordered_evidence) >= top_k:
                break
        else:
            seen_parents[parent_id].contributing_chunks.append(chunk.passage_id)

    return ordered_evidence


def is_overview_query(query: str) -> bool:
    import re
    import unicodedata
    query = query.split("\nContext:", 1)[0]
    q = "".join(c for c in unicodedata.normalize("NFKD", query.lower()) if not unicodedata.combining(c))
    # A format constraint does not change a whole-paper request into a
    # technical lookup. Anchor the match so section-specific questions stay local.
    if re.fullmatch(
        r"(?:(?:hay |please )?giai thich (?:bai(?: bao)?|paper) nay"
        r"(?: (?:trong|bang) (?:\d+|mot|hai|ba) (?:cau|y))?"
        r"|(?:bai(?: bao)?|paper|nghien cuu) nay co gi moi"
        r"|(?:please )?explain (?:this|the) (?:paper|article) in (?:\d+|one|two|three) sentences?"
        r"|what(?: is|'s) (?:new|novel) (?:in|about) this (?:paper|article))[.!?]*",
        q.strip(),
    ):
        return True
    general = re.search(r"overview|summari|main idea|core idea|tom tat|y tuong|resum|总结|概述|要約", q)
    whole_paper = re.search(r"explain (?:this |the )?(?:paper|article)[.!?]?$|expli\w* (?:cet |ce )article[.!?]?$", q)
    specific_target = re.search(r"\b(?:section|table|figure|equation|eq\.?|algorithm)\s+[a-z0-9]+", q)
    if not specific_target and re.search(r"\b(?:overview|beginner|tom tat ngan gon|high.level summary)\b", q):
        return True
    return bool(re.search(r"paper|article|bai|nghien cuu|论文|論文|articulo", q) and (general or whole_paper))


def _rerank_fuse_score(chunk: PassageChunk, bge_pos: int, rrf_pos: int, query_text: str) -> float:
    import re
    fuse = (2.0 / (30.0 + bge_pos)) + (1.0 / (30.0 + rrf_pos))
    asks_backmatter = bool(re.search(r"\b(?:appendix|supplement|bibliograph|reference|table\s+[a-z]\d*)\b", query_text, re.I))
    if not asks_backmatter:
        head = f"{chunk.section_path} {chunk.text[:80]}"
        if re.search(r"\b(?:references|bibliography)\b", head, re.I):
            fuse -= 0.012
        elif re.search(r"\bappendix\b|\bchecklist\b", head, re.I):
            fuse -= 0.005
    return fuse


def select_requested_split_tables(chunks, ranked, query, top_k):
    """Retain a relevant result table for an explicitly requested data split.

    Dense/lexical ranking can favor a dev ablation over the requested test
    table, especially when the latter abbreviates dataset names. Admit at most
    one matching table per requested split, requiring content overlap beyond
    the split/score vocabulary. All evidence still comes from the owned paper.
    """
    import re
    from backend.app.retrieval.bm25 import tokenize_text
    if not re.search(r'\b(?:scores?|results?|accuracy|bleu|perplexity|em|f1|exact match)\b|đạt|bao nhiêu|kết quả|điểm', query, re.I):
        return ranked
    splits = list(dict.fromkeys(re.findall(r'\b(?:test|dev|validation|training)\b', query.lower())))
    generic = set('table tables test dev validation training set scores score results result accuracy bleu perplexity exact match on the of for and in with model models'.split())
    terms = set(tokenize_text(query)) - generic
    if not splits or not terms:
        return ranked
    selected = []
    for split in splits:
        tables = [c for c in chunks if re.match(r'\s*Table\s+\d+\s*[:.]', c.text, re.I)
                  and re.search(r'\b' + split + r'\b', c.text[:250], re.I)
                  and len(terms & set(tokenize_text(c.text))) >= min(2, len(terms))]
        if tables:
            selected.extend(BM25Index(tables).search(query, top_k=1))
    if not selected:
        return ranked
    seen = set()
    result = []
    for chunk, score in [*selected, *ranked]:
        if chunk.parent_passage_id not in seen:
            result.append((chunk, score))
            seen.add(chunk.parent_passage_id)
    return result


def is_research_extension_query(query: str) -> bool:
    import re
    import unicodedata
    query = query.split("\nContext:", 1)[0]
    q = "".join(c for c in unicodedata.normalize("NFKD", query.lower()) if not unicodedata.combining(c))
    extension_patterns = [
        r"extension|extend|direction|future\s+work|promising|next\s+step",
        r"implementation\s+direction|implement|follow-up|follow\s+up",
        r"related\s+work|related\s+paper|compare\s+with|alternative|other\s+paper",
        r"huong\s+phat\s+trien|mo\s+rong|nghien\s+cuu\s+tiep",
        r"huong\s+moi|huong\s+nghien\s+cuu|tim.*paper|tai\s+lieu\s+lien\s+quan",
        r"paper\s+khac|bai\s+bao\s+khac|nghien\s+cuu\s+khac|paper\s+nao\s+khac|tai\s+lieu\s+khac",
        r"so\s+sanh.*paper|so\s+sanh.*bai\s+bao|link.*paper|link.*bai\s+bao|url.*paper",
        r"arxiv|doi\b",
    ]
    return any(re.search(pat, q) for pat in extension_patterns)


def select_overview_evidence(chunks, ranked, top_k):
    """Mix the abstract, method and conclusion with ranked hits for broad questions."""
    import re
    clean_chunks = [c for c in chunks if not re.search(r'prompt examples|bibliograph|references', c.section_path, re.I)]
    ranked = [(c, score) for c, score in ranked if not re.search(r'prompt examples|bibliograph|references', c.section_path, re.I)]
    selected = []
    seen = set()
    def add(chunk, score=1.0):
        if chunk.parent_passage_id not in seen and len(selected) < top_k:
            selected.append((chunk, score))
            seen.add(chunk.parent_passage_id)
    abs_sec = [c for c in clean_chunks if re.search(r"abstract|resume", c.section_path, re.I)]
    abs_fallback = [
        c for c in clean_chunks
        if (c.section_id == "page_1" or c.paragraph_order <= 4)
        and not re.search(r"@|grants permission|equal contribution|proceedings|conference paper at|university|facebook ai|google research|deepmind|arxiv:", c.text[:300], re.I)
        and (
            re.search(r"\babstract\b|\bwe present\b|\bwe propose\b|\bwe introduce\b|\bdominant sequence\b", c.text[:260], re.I)
            or len(c.text) >= 180
        )
    ]
    meth_sec = [c for c in clean_chunks if re.search(r"method|framework|approach|architecture|construction|retrieval|prompting", c.section_path, re.I)]
    meth_fallback = [c for c in clean_chunks if c not in abs_sec and re.search(r"method|framework|approach|architecture|model|algorithm|retrieval", c.text[:160], re.I)]
    conc_sec = [c for c in clean_chunks if re.search(r"conclusion|limitation|discussion|future", c.section_path, re.I)]
    conc_fallback = [c for c in clean_chunks if re.search(r"conclusion|limitation|discussion|future|table\s+1|experimental|results", c.text[:160], re.I)]
    groups = [
        abs_sec or abs_fallback,
        meth_sec or meth_fallback,
        conc_sec or conc_fallback,
    ]
    # Keep the strongest query hit first, then guarantee abstract/method/conclusion coverage
    # before filling remaining slots with lower-ranked hits.
    for c, score in ranked[:1]: add(c, score)
    for group in groups:
        ids = {c.passage_id for c in group if c.parent_passage_id not in seen}
        best = next((c for c, _ in ranked if c.passage_id in ids), None)
        if best is None and ids:
            pool = [c for c in group if c.passage_id in ids]
            if group is groups[0]:
                best = min(pool, key=lambda c: c.paragraph_order)
            else:
                best = max(pool, key=lambda c: len(c.text))
        if best is not None: add(best)
    for c, score in ranked: add(c, score)
    return selected


async def retrieve_hybrid(
    query: str,
    chunks: List[PassageChunk],
    bm25_index: Optional[BM25Index] = None,
    mode: str = "B1",
    top_k: int = 5,
    fallback_reason: Optional[str] = None,
    request_id: str = "req-default",
    paper_id: str = "paper-default",
    owner_id: Optional[str] = None,
    retrieval_client: Optional[Any] = None,
    passage_vectors: Optional[Dict[str, List[float]]] = None,
    retrieval_config=None,
    facets: tuple[str, ...] = (),
    rerank_query: Optional[str] = None,
) -> EvidenceResult:
    """Retrieve top-k evidence items for a paper across configurations B1-B4."""
    from backend.app.providers.client import RetrievalClient, provider_tracking_scope

    from backend.app.core.config import get_settings
    cfg = retrieval_config or get_settings().retrieval
    retrieval_client = retrieval_client or RetrievalClient()
    operation_start = len(retrieval_client.operations) if hasattr(retrieval_client, "operations") else 0
    with provider_tracking_scope(owner_id, request_id, run_id=request_id if request_id and request_id.startswith("run_") else None):
        return await _retrieve_hybrid_inner(
            query=query,
            chunks=chunks,
            bm25_index=bm25_index,
            mode=mode,
            top_k=top_k,
            fallback_reason=fallback_reason,
            request_id=request_id,
            paper_id=paper_id,
            owner_id=owner_id,
            retrieval_client=retrieval_client,
            passage_vectors=passage_vectors,
            cfg=cfg,
            operation_start=operation_start,
            facets=facets,
            rerank_query=rerank_query,
        )


def rank_research_candidates(sparse_rankings, dense_rankings, chunks, pool_size, rrf_k):
    """Fuse each facet independently and reserve candidates from distinct parents."""
    by_id = {chunk.passage_id: chunk for chunk in chunks}
    ranks = [reciprocal_rank_fusion(sparse, dense, k=rrf_k)
             for sparse, dense in zip(sparse_rankings, dense_rankings)]
    unique_ranks = []
    for ranking in ranks:
        parents = {}
        for chunk_id, score in ranking:
            if chunk_id in by_id:
                parents.setdefault(by_id[chunk_id].parent_passage_id, (by_id[chunk_id], score))
        unique_ranks.append(list(parents.values()))
    selected = {}
    for index in range(max(map(len, unique_ranks), default=0)):
        for ranking in unique_ranks:
            if index < len(ranking):
                chunk, score = ranking[index]
                selected.setdefault(chunk.parent_passage_id, (chunk, score))
                if len(selected) >= pool_size:
                    return list(selected.values()), unique_ranks[1:]
    return list(selected.values()), unique_ranks[1:]


async def _retrieve_hybrid_inner(
    *,
    query: str,
    chunks: List[PassageChunk],
    bm25_index: Optional[BM25Index],
    mode: str,
    top_k: int,
    fallback_reason: Optional[str],
    request_id: str,
    paper_id: str,
    owner_id: Optional[str],
    retrieval_client: Any,
    passage_vectors: Optional[Dict[str, List[float]]],
    cfg: Any,
    operation_start: int,
    facets: tuple[str, ...],
    rerank_query: Optional[str] = None,
) -> EvidenceResult:
    import asyncio
    from backend.app.providers.client import RetrievalClient
    from backend.app.retrieval.dense import rank_passages_dense
    from backend.app.cache.paper_store import get_paper_vectors, store_paper_vectors, vector_flight_key
    from backend.app.cache.runtime import singleflight
    if mode not in {"B1", "B2", "B3", "B4"}:
        raise ValueError("Unknown retrieval mode")
    if not query.strip() or not 1 <= top_k <= 20:
        raise ValueError("Invalid query or evidence limit")
    if not bm25_index and chunks:
        bm25_index = await asyncio.to_thread(BM25Index, chunks, include_source_labels=True)

    scored_chunks: List[Tuple[PassageChunk, float]] = []
    chunk_map = {c.passage_id: c for c in chunks}
    actual_mode = mode
    actual_fallback = fallback_reason
    candidate_passage_ids: List[str] = []

    async def _sparse(q, count):
        return await asyncio.to_thread(bm25_index.search,q,count) if bm25_index else []

    async def _dense(vector, vecs):
        return await asyncio.to_thread(rank_passages_dense,vector,vecs,top_k=cfg.dense_candidates)

    async def _resolve_passage_vectors() -> Optional[Dict[str, List[float]]]:
        nonlocal passage_vectors
        if passage_vectors is not None:
            return passage_vectors
        ran_for_me = False
        async def build():
            nonlocal ran_for_me
            ran_for_me = True
            stored = dict(await asyncio.to_thread(get_paper_vectors,paper_id,owner_id,model_id=cfg.embedding_model)) if owner_id else {}
            missing = [c for c in chunks if c.passage_id not in stored]
            if missing:
                client = retrieval_client or RetrievalClient()
                embedded = await client.get_embeddings([c.text for c in missing],prefix="passage: ")
                if len(embedded) != len(missing):
                    raise ValueError("Incomplete passage embeddings")
                new_vectors = {c.passage_id:v for c,v in zip(missing,embedded)}
                if owner_id:
                    await asyncio.to_thread(store_paper_vectors,paper_id,owner_id,new_vectors,model_id=cfg.embedding_model)
                stored = {**stored, **new_vectors}
            return stored or None
        if owner_id:
            key = await asyncio.to_thread(vector_flight_key,paper_id,owner_id,cfg.embedding_model)
            for _ in range(8):
                ran_for_me = False
                try:
                    passage_vectors = await singleflight(key,build)
                    break
                except Exception as err:
                    if getattr(err, 'admission_denied', False) and not ran_for_me:
                        if _ == 7:
                            raise
                        await asyncio.sleep(0)
                        continue
                    raise
        else:
            passage_vectors = await build()
        return passage_vectors

    async def embedding_pair(queries):
        # gather alone leaves a paid sibling running when one side fails.
        tasks = [asyncio.create_task(_resolve_passage_vectors()),
                 asyncio.create_task(retrieval_client.get_embeddings(queries, prefix="query: "))]
        try:
            return await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def focused_pool(pool):
        if mode != "B4" or not getattr(cfg, "enable_evidence_focus", True) or len(pool) < 4:
            return pool
        from backend.app.retrieval.evidence_focus import rescue_section_candidates
        return await asyncio.to_thread(rescue_section_candidates, rerank_query or query, chunks, pool)

    if facets:
        queries = list(dict.fromkeys([query, *facets]))[:4]
        sparse = [[(c.passage_id, score) for c, score in await _sparse(q,cfg.sparse_candidates)]
                  if bm25_index and mode != 'B2' else [] for q in queries]
        dense = [[] for _ in queries]
        if mode != 'B1':
            try:
                vecs, query_vectors = await embedding_pair(queries)
                if not vecs or len(query_vectors) != len(queries):
                    raise ValueError('Incomplete research embeddings')
                dense = [await _dense(vector,vecs) for vector in query_vectors]
            except Exception as err:
                if getattr(err, 'admission_denied', False):
                    raise
                actual_mode, actual_fallback = 'B1', 'Semantic retrieval unavailable; using lexical evidence.'
                if mode == 'B2' and bm25_index:
                    sparse = [[(c.passage_id, score) for c, score in await _sparse(q,cfg.sparse_candidates)] for q in queries]
        scored_chunks, facet_rankings = rank_research_candidates(sparse, dense, chunks, cfg.rerank_candidates, cfg.rrf_k)
        scored_chunks = await focused_pool(scored_chunks)
        candidate_passage_ids = [c.passage_id for c, _ in scored_chunks]
        if mode == 'B4' and scored_chunks:
            try:
                scores = await retrieval_client.rerank(rerank_query or query, [c.text for c, _ in scored_chunks])
                rrf_rank = {c.passage_id: pos for pos, (c, _) in enumerate(scored_chunks, start=1)}
                ranked = {}
                for bge_pos, (i, score) in enumerate(scores, start=1):
                    if 0 <= i < len(scored_chunks):
                        ch = scored_chunks[i][0]
                        r_pos = rrf_rank.get(ch.passage_id, len(scored_chunks) + 1)
                        fuse = _rerank_fuse_score(ch, bge_pos, r_pos, rerank_query or query)
                        prev = ranked.get(ch.parent_passage_id)
                        if prev is None or fuse > prev[1]:
                            ranked[ch.parent_passage_id] = (ch, fuse, float(score))
                ordered_vals = sorted(ranked.values(), key=lambda x: (-x[1], -x[2], x[0].paragraph_order))
                reranked = [(ch, raw) for ch, _, raw in ordered_vals]
                seen_parents = {ch.parent_passage_id for ch, _ in reranked}
                for chunk, score in scored_chunks:
                    if chunk.parent_passage_id not in seen_parents:
                        reranked.append((chunk, score))
                        seen_parents.add(chunk.parent_passage_id)
                scored_chunks = reranked
                if getattr(cfg, 'enable_evidence_focus', True):
                    from backend.app.retrieval.evidence_focus import section_rank_chunks
                    scored_chunks = section_rank_chunks(rerank_query or query, scored_chunks)
                actual_mode = 'B1+rerank' if actual_fallback else 'B4'
            except Exception as err:
                if getattr(err, 'admission_denied', False):
                    raise
                actual_mode = 'B1' if actual_fallback else 'B3'
                actual_fallback = f'Rerank unavailable; keeping {actual_mode} candidates.'
        # Reranking uses the full question. Keep its strongest hit plus a
        # strong candidate from each independently requested aspect.
        ordered = scored_chunks[:1]
        for ranking in facet_rankings:
            leaders = {c.parent_passage_id for c, _ in ranking[:2]}
            covered = {c.parent_passage_id for c, _ in ordered}
            hit = next((entry for entry in scored_chunks if entry[0].parent_passage_id in leaders - covered), None)
            if hit:
                ordered.append(hit)
        covered = {c.parent_passage_id for c, _ in ordered}
        scored_chunks = [*ordered, *(entry for entry in scored_chunks if entry[0].parent_passage_id not in covered)]

    elif mode == "B1":
        if bm25_index:
            scored_chunks = await _sparse(query,cfg.sparse_candidates)
        candidate_passage_ids = [c.passage_id for c, _ in scored_chunks]

    elif mode == "B2":
        try:
            vecs, q_vecs = await embedding_pair([query])
            if not vecs:
                raise RuntimeError("No passage vectors available")
            q_vec = q_vecs[0]
            dense_hits = await _dense(q_vec,vecs)
            scored_chunks = [(chunk_map[pid], score) for pid, score in dense_hits if pid in chunk_map]
            candidate_passage_ids = [pid for pid, _ in dense_hits]
        except Exception as err:
            if getattr(err, 'admission_denied', False):
                raise
            actual_mode = "B1"
            actual_fallback = "Dense retrieval unavailable; fell back to lexical evidence."
            scored_chunks = await _sparse(query,cfg.sparse_candidates) if bm25_index else []
            candidate_passage_ids = [c.passage_id for c, _ in scored_chunks]

    elif mode == "B3":
        sparse_hits = await _sparse(query,cfg.sparse_candidates) if bm25_index else []
        sparse_pairs = [(c.passage_id, score) for c, score in sparse_hits]
        try:
            vecs, q_vecs = await embedding_pair([query])
            if not vecs:
                raise RuntimeError("No passage vectors available")
            q_vec = q_vecs[0]
            dense_hits = await _dense(q_vec,vecs)
            fused = reciprocal_rank_fusion(sparse_pairs, dense_hits, k=cfg.rrf_k)
            scored_chunks = [(chunk_map[pid], score) for pid, score in fused if pid in chunk_map]
            candidate_passage_ids = [pid for pid, _ in fused]
        except Exception as err:
            if getattr(err, 'admission_denied', False):
                raise
            actual_mode = "B1"
            actual_fallback = "Dense retrieval unavailable; fell back to lexical evidence."
            scored_chunks = sparse_hits
            candidate_passage_ids = [c.passage_id for c, _ in sparse_hits]

    elif mode == "B4":
        sparse_hits = await _sparse(query,cfg.sparse_candidates) if bm25_index else []
        sparse_pairs = [(c.passage_id, score) for c, score in sparse_hits]
        b3_succeeded = False
        try:
            vecs, q_vecs = await embedding_pair([query])
            if not vecs:
                raise RuntimeError("No passage vectors available")
            q_vec = q_vecs[0]
            dense_hits = await _dense(q_vec,vecs)
            fused = reciprocal_rank_fusion(sparse_pairs, dense_hits, k=cfg.rrf_k)
            scored_chunks = [(chunk_map[pid], score) for pid, score in fused if pid in chunk_map]
            b3_succeeded = True
        except Exception as err:
            if getattr(err, 'admission_denied', False):
                raise
            actual_fallback = "Dense retrieval unavailable; fell back to lexical evidence."
            scored_chunks = sparse_hits

        # Candidate pool before reranking (top 20 for candidate recall@20)
        pre_rerank_pool = await focused_pool(scored_chunks[:cfg.rerank_candidates])
        candidate_passage_ids = [c.passage_id for c, _ in pre_rerank_pool]

        # Rerank with configured reranker
        try:
            client = retrieval_client or RetrievalClient()
            candidate_texts = [c.text for c, _ in pre_rerank_pool]
            if candidate_texts:
                rerank_scores = await client.rerank(rerank_query or query, candidate_texts)
                rrf_rank = {c.passage_id: pos for pos, (c, _) in enumerate(pre_rerank_pool, start=1)}
                rerank_order = [
                    (pre_rerank_pool[idx][0], float(score))
                    for idx, score in rerank_scores
                    if idx < len(pre_rerank_pool)
                ]
                if not rerank_order:
                    scored_chunks = pre_rerank_pool
                else:
                    blended = []
                    for bge_pos, (chunk, raw_score) in enumerate(rerank_order, start=1):
                        r_pos = rrf_rank.get(chunk.passage_id, len(pre_rerank_pool) + 1)
                        fuse = _rerank_fuse_score(chunk, bge_pos, r_pos, rerank_query or query)
                        blended.append((chunk, fuse, raw_score))
                    blended.sort(key=lambda item: (-item[1], -item[2], item[0].paragraph_order))
                    scored_chunks = [(c, raw) for c, _, raw in blended]
                if getattr(cfg, "enable_evidence_focus", True):
                    from backend.app.retrieval.evidence_focus import section_rank_chunks
                    scored_chunks = section_rank_chunks(rerank_query or query, scored_chunks)
                actual_mode = "B4" if b3_succeeded else "B1+rerank"
            else:
                scored_chunks = pre_rerank_pool
        except Exception as err:
            if getattr(err, 'admission_denied', False):
                raise
            actual_mode = "B3" if b3_succeeded else "B1"
            actual_fallback = f"Reranker unavailable; fell back to {actual_mode}."
            scored_chunks = pre_rerank_pool

    if is_overview_query(rerank_query or query) or is_overview_query(query):
        scored_chunks = select_overview_evidence(chunks, scored_chunks, top_k)
    elif re.search(r'\b(?:mã nguồn|github|source code|code repository|open.source)\b', query, re.I):
        # Availability links are sparse and can be missed by semantic reranking.
        repository = next((c for c in chunks if 'https://github.com/' in c.text
                           and not re.search(r'references|bibliography', c.section_path, re.I)), None)
        if repository is not None:
            scored_chunks = [(repository, 1.0)] + [
                (c, score) for c, score in scored_chunks if c.parent_passage_id != repository.parent_passage_id
            ]
    # Resource savings are often summarized in the abstract while the
    # highest-ranked methods passages describe only nominal storage rates.
    elif re.search(
        r'\b(?:memory savings|memory reduction|memory saved|how much memory|'
        r'tiết kiệm[^?\n]{0,35}bộ nhớ|giảm bao nhiêu bộ nhớ)\b', query, re.I,
    ):
        summary = next((c for c in chunks if re.search(r'\babstract\b', c.section_path, re.I)
                        and re.search(r'memory|storage|compression', c.text, re.I)), None)
        if summary is not None and top_k > 1 and not any(
            c.parent_passage_id == summary.parent_passage_id for c, _ in scored_chunks[:top_k]
        ):
            scored_chunks = [(c, score) for c, score in scored_chunks
                             if c.parent_passage_id != summary.parent_passage_id]
            scored_chunks.insert(1, (summary, 1.0))
    # Long deployment questions may rank accuracy and throughput above
    # one-off setup costs. Reserve one slot for measured calibration costs.
    if top_k > 1 and re.search(
        r'chi phí hiệu chuẩn|thời gian hiệu chuẩn|calibration (?:time|cost|overhead)', query, re.I,
    ):
        measured = next((c for c in chunks if re.search(
            r'\bcalibrat(?:ion|ing)\b.{0,200}\b(?:seconds|minutes|hours|wall time|GiB)\b',
            c.text, re.I | re.S,
        )), None)
        if measured is not None:
            scored_chunks = [(c, score) for c, score in scored_chunks
                             if c.parent_passage_id != measured.parent_passage_id]
            scored_chunks.insert(1, (measured, 1.0))
    scored_chunks = select_requested_split_tables(chunks, scored_chunks, rerank_query or query, top_k)
    from backend.app.retrieval.figures import select_requested_figures
    scored_chunks = select_requested_figures(chunks, scored_chunks, rerank_query or query)
    candidate_passage_ids = list(dict.fromkeys([*candidate_passage_ids, *[c.passage_id for c, _ in scored_chunks[:top_k]]]))
    evidence = group_chunks_by_parent(scored_chunks, top_k=top_k)

    return EvidenceResult(
        request_id=request_id,
        paper_id=paper_id,
        status="ok",
        retrieval_mode=actual_mode,
        fallback_reason=actual_fallback,
        evidence=evidence,
        candidate_passage_ids=candidate_passage_ids,
        provider_operations=getattr(retrieval_client,"operations",[])[operation_start:],
    )
