"""Accept arXiv papers and coordinate indexing.

Accept paragraphs the user has consented to send. Validate the arXiv
source, version, structure, and input limits, then compute the content
hash on the server. Reuse paper_id for the same owner, content, and
index configuration.

Chunk paragraphs with chunking.py and build BM25 to reach lexical_ready.
Track embedding progress by batch and set semantic_ready once all
matching vectors are stored.
"""

import asyncio
from backend.app import policy
import hashlib
import json
import re
import uuid
from urllib.parse import urlsplit
from fastapi import HTTPException, status

from backend.app.core.config import get_settings
from backend.app.core.schemas import (
    PaperIngestRequest,
    PaperIngestResponse,
)
from backend.app.core.limits import check_budget_or_raise, check_quota_or_raise
from backend.app.cache.paper_store import (
    find_existing_paper,
    store_paper_and_chunks,
    get_paper_status,
)
from backend.app.retrieval.chunking import chunk_paper


def compute_content_hash(paper_req: PaperIngestRequest) -> str:
    """Compute deterministic SHA-256 hash over normalized section and paragraph content."""
    # Include source locators, section membership, offsets, flags and field boundaries.
    # Hashing text alone lets a client poison citation coordinates with matching text.
    payload = paper_req.model_dump(mode="json")
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()



def validate_paper_limits(paper_req: PaperIngestRequest) -> None:
    """Enforce body size, chunk counts, and origin limits."""
    settings = get_settings()

    url = urlsplit(paper_req.canonical_url)
    official = (url.scheme == "https" and url.netloc == "arxiv.org" and not url.query and not url.fragment
                and url.path in {f"/html/{paper_req.arxiv_id}{paper_req.version}",
                                 f"/abs/{paper_req.arxiv_id}{paper_req.version}",
                                 f"/html/{paper_req.arxiv_id}", f"/abs/{paper_req.arxiv_id}"})
    local = settings.app.environment == "development" and url.scheme == "http" and url.hostname == "localhost"
    if not (official or local):
        raise HTTPException(status_code=400,detail="Source URL must identify this paper on arxiv.org")

    # Compute total body size in bytes
    total_bytes = sum(len(p.text.encode("utf-8")) for p in paper_req.paragraphs)
    if total_bytes > settings.limits.max_body_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Paper body size ({total_bytes} bytes) exceeds limit ({settings.limits.max_body_bytes} bytes)",
        )


async def _verified_public_source(paper_req, content_hash: str | None = None):
    # Only the server parser's exact edition can enter the shared namespace.
    # Client DOM parsers still work, with owner-private artifacts.
    from backend.app.catalog_reader import PARSER_VERSION, get_reader
    if (paper_req.parser_version not in {"web-html-1.1", "web-html-1.2", PARSER_VERSION} or
            not re.fullmatch(r'v[1-9]\d*',paper_req.version) or get_settings().mock_providers):
        return None
    try:
        reader = await get_reader(paper_req.arxiv_id + paper_req.version)
    except (HTTPException, OSError, ValueError):
        return None
    expected_hash = content_hash or await asyncio.to_thread(compute_content_hash, paper_req)
    reader_hash = await asyncio.to_thread(compute_content_hash, reader.ingest)
    return reader if (reader.paper.id == paper_req.arxiv_id + paper_req.version and
                      reader.ingest.arxiv_id == paper_req.arxiv_id and reader.ingest.version == paper_req.version and
                      reader_hash == expected_hash) else None


@policy.worker()
async def _warm_paper_vectors_bg(paper_id: str, owner_id: str) -> None:
    """Pre-warm dense passage vectors in the background while the user reads the paper.

    Uses the exact same singleflight key as retrieve_hybrid so an immediate question
    shares the in-flight embedding work with zero duplicate API calls or billing.
    """
    try:
        policy.owned(paper_id, owner_id, "embed", "external")
    except HTTPException:
        return
    try:
        settings = get_settings()
        if (
            settings.mock_providers
            or settings.retrieval.default_mode not in {"B2", "B3", "B4"}
            or not (settings.api_key or settings.retrieval_api_key)
        ):
            return
        from backend.app.cache.paper_store import (
            get_paper_chunks,
            get_paper_vectors,
            store_paper_vectors,
            vector_flight_key,
        )
        from backend.app.cache.runtime import singleflight
        from backend.app.providers.client import RetrievalClient

        model_id = settings.retrieval.embedding_model
        key = await asyncio.to_thread(vector_flight_key, paper_id, owner_id, model_id)

        async def _build():
            chunks = await asyncio.to_thread(get_paper_chunks, paper_id, owner_id)
            if not chunks:
                return None
            stored = dict(await asyncio.to_thread(get_paper_vectors, paper_id, owner_id, model_id=model_id))
            missing = [c for c in chunks if c.passage_id not in stored]
            if not missing:
                return stored
            client = RetrievalClient()
            client.owner_id = owner_id
            client.request_id = f"warm-{paper_id}"
            embedded = await client.get_embeddings([c.text for c in missing], prefix="passage: ")
            if len(embedded) != len(missing):
                return stored or None
            new_vectors = {c.passage_id: v for c, v in zip(missing, embedded)}
            await asyncio.to_thread(store_paper_vectors, paper_id, owner_id, new_vectors, model_id=model_id)
            return {**stored, **new_vectors}

        await singleflight(key, _build)
    except Exception:
        # Background warm-up is strictly best-effort and must never disrupt ingestion.
        return


def _existing_ready_paper(paper_req: PaperIngestRequest, owner_id: str, content_hash: str) -> PaperIngestResponse | None:
    existing_paper_id = find_existing_paper(
        owner_id=owner_id,
        arxiv_id=paper_req.arxiv_id,
        version=paper_req.version,
        content_hash=content_hash,
    )
    existing_status = get_paper_status(existing_paper_id, owner_id) if existing_paper_id else None
    if existing_status and existing_status.lexical_ready:
        return PaperIngestResponse(
            paper_id=existing_paper_id,
            index_status="ready",
            lexical_ready=True,
            semantic_ready=existing_status.semantic_ready,
            content_hash=content_hash,
        )
    return None


async def ingest_paper(paper_req: PaperIngestRequest, owner_id: str) -> PaperIngestResponse:
    from backend.app.cache.runtime import singleflight
    validate_paper_limits(paper_req)
    policy.require(paper_req.arxiv_id + paper_req.version, "parse", "cache", "index")
    content_hash = await asyncio.to_thread(compute_content_hash, paper_req)
    async def build():
        existing = await asyncio.to_thread(_existing_ready_paper, paper_req, owner_id, content_hash)
        if existing is not None:
            return existing
        source = await _verified_public_source(paper_req, content_hash)
        return await asyncio.to_thread(_ingest_paper, paper_req, owner_id, content_hash, source)
    response = await singleflight((get_settings().db_path,"ingest",owner_id,content_hash),build)
    settings = get_settings()
    if (
        response.lexical_ready
        and not response.semantic_ready
        and not settings.mock_providers
        and settings.retrieval.default_mode in {"B2", "B3", "B4"}
        and (settings.api_key or settings.retrieval_api_key)
    ):
        asyncio.create_task(_warm_paper_vectors_bg(response.paper_id, owner_id))
    return response


def _ingest_paper(paper_req,owner_id,content_hash,source):
    # Check if this owner already indexed this exact paper version/content
    existing_paper_id = find_existing_paper(
        owner_id=owner_id,
        arxiv_id=paper_req.arxiv_id,
        version=paper_req.version,
        content_hash=content_hash,
    )
    existing_status = get_paper_status(existing_paper_id, owner_id) if existing_paper_id else None
    if existing_status and existing_status.lexical_ready:
        return PaperIngestResponse(
            paper_id=existing_paper_id,
            index_status="ready" if existing_status and existing_status.lexical_ready else "indexing",
            lexical_ready=existing_status.lexical_ready if existing_status else True,
            semantic_ready=existing_status.semantic_ready if existing_status else False,
            content_hash=content_hash,
        )

    from backend.app.core.capacity import ensure_work_capacity
    ensure_work_capacity()

    # Enforce server-side token/cost budget before new paper indexing
    check_budget_or_raise(owner_id)
    # New paper indexing consumes new_indexes quota
    check_quota_or_raise(owner_id, "new_indexes")

    paper_id = existing_paper_id or f"paper_{uuid.uuid4().hex[:12]}"
    settings = get_settings()
    chunks = chunk_paper(
        paper_req.paragraphs,
        max_tokens=settings.retrieval.max_passage_tokens,
        paper_id=paper_id,
    )

    if len(chunks) > settings.limits.max_chunks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Paper produced {len(chunks)} chunks, exceeding max limit of {settings.limits.max_chunks}",
        )

    # Store paper, sections, passages, and initialize in-memory BM25 index
    store_paper_and_chunks(
        paper_id=paper_id,
        owner_id=owner_id,
        paper_req=paper_req,
        content_hash=content_hash,
        chunks=chunks,
        lexical_ready=True,
        semantic_ready=False,
        verified_source=source,
    )

    final_status = get_paper_status(paper_id, owner_id)
    actual_lexical = bool(final_status and final_status.lexical_ready)
    actual_semantic = bool(final_status and final_status.semantic_ready)

    return PaperIngestResponse(
        paper_id=paper_id,
        index_status="ready" if actual_lexical else "indexing",
        lexical_ready=actual_lexical,
        semantic_ready=actual_semantic,
        content_hash=content_hash,
    )
