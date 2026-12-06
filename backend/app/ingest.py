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


async def _verified_public_source(paper_req):
    # Only the server parser's exact edition can enter the shared namespace.
    # Client DOM parsers still work, with owner-private artifacts.
    if (paper_req.parser_version not in {"web-html-1.1", "web-html-1.2"} or
            not re.fullmatch(r'v[1-9]\d*',paper_req.version) or get_settings().mock_providers):
        return None
    from backend.app.catalog_reader import get_reader
    try:
        reader = await get_reader(paper_req.arxiv_id + paper_req.version)
    except (HTTPException, OSError, ValueError):
        return None
    return reader if (reader.paper.id == paper_req.arxiv_id + paper_req.version and
                      reader.ingest.arxiv_id == paper_req.arxiv_id and reader.ingest.version == paper_req.version and
                      compute_content_hash(reader.ingest) == compute_content_hash(paper_req)) else None


async def ingest_paper(paper_req: PaperIngestRequest, owner_id: str) -> PaperIngestResponse:
    from backend.app.cache.runtime import singleflight
    validate_paper_limits(paper_req)
    content_hash = compute_content_hash(paper_req)
    async def build():
        source = await _verified_public_source(paper_req)
        return await asyncio.to_thread(_ingest_paper,paper_req,owner_id,content_hash,source)
    return await singleflight((get_settings().db_path,"ingest",owner_id,content_hash),build)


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
