"""Expose POST /api/v1/retrieve for Evidence Mode.

Authenticate the owner and check access to paper_id. Validate the
question, top-k, and index readiness before passing the loaded paper and
index to the retrieval engine.

Return EvidenceResult with source passages, ranks, retrieval_mode, and
fallback_reason when applicable. Return the appropriate status while
indexing is in progress so the side panel can keep polling.
"""

from datetime import datetime, timezone
import hashlib
import json
import time
from backend.app import policy
from fastapi import APIRouter, Depends, HTTPException, status

from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.core.public import public_payload
from backend.app.core.security import get_current_user
from backend.app.core.schemas import (
    RetrieveRequest,
    EvidenceResult,
)
from backend.app.cache.paper_store import (
    cache_policy,
    get_paper_status,
    get_paper_chunks,
    get_bm25_index,
    purge_derived_artifacts,
)
from backend.app.cache.runtime import singleflight
from backend.app.retrieval.hybrid import retrieve_hybrid

router = APIRouter(tags=["retrieve"])
_inflight_retrievals: dict[tuple[str, str, str], dict[str, object]] = {}


def _request_fingerprint(payload: RetrieveRequest, mode: str, top_k: int) -> str:
    canonical = json.dumps(
        {"paper_id": payload.paper_id, "question": payload.question, "top_k": top_k, "mode": mode},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _lookup_cached_retrieval(
    owner_id: str,
    paper_id: str,
    request_id: str,
    fingerprint: str,
    *,
    db_path: str | None = None,
) -> EvidenceResult | None:
    row = get_connection(db_path).execute(
        "SELECT request_fingerprint, response_json, created_at FROM retrieval_requests WHERE owner_id = ? AND request_id = ?",
        (owner_id, request_id),
    ).fetchone()
    if not row:
        return None
    if row["request_fingerprint"] != fingerprint:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Request ID '{request_id}' has already been used with a different retrieval request.",
        )
    expired = False
    if row["response_json"]:
        ttl = cache_policy(db_path)["ttl_seconds"]
        try:
            created_ts = datetime.fromisoformat(row["created_at"]).timestamp()
        except ValueError:
            created_ts = 0.0
        if created_ts <= time.time() - ttl:
            expired = True
            with transaction(db_path) as conn:
                conn.execute(
                    "UPDATE retrieval_requests SET response_json = '' WHERE owner_id = ? AND request_id = ? AND response_json != ''",
                    (owner_id, request_id),
                )
    if not row["response_json"] or expired:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This retrieval request has expired. Submit the search with a new request ID.",
        )
    if not get_paper_status(paper_id, owner_id, db_path=db_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Paper not found or unauthorized",
        )
    return EvidenceResult.model_validate_json(row["response_json"])


@router.post("/retrieve", response_model=EvidenceResult)
@policy.worker()
async def post_retrieve(
    payload: RetrieveRequest,
    user_id: str = Depends(get_current_user),
) -> EvidenceResult:
    """Perform evidence retrieval for the authenticated owner and paper."""
    policy.owned(payload.paper_id, user_id, "cache", "index", "quote")
    if payload.mode and payload.mode != "B1":
        policy.owned(payload.paper_id, user_id, "embed", "external")
    settings = get_settings()
    db_key = settings.db_path
    mode = payload.mode or "B1"
    top_k = min(payload.top_k, 20)
    fingerprint = _request_fingerprint(payload, mode, top_k)

    cached = _lookup_cached_retrieval(user_id, payload.paper_id, payload.request_id, fingerprint, db_path=db_key)
    if cached is not None:
        return cached

    inflight_key = (db_key, user_id, payload.request_id)
    entry = _inflight_retrievals.get(inflight_key)
    if entry is not None and entry["fp"] != fingerprint:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Request ID '{payload.request_id}' has already been used with a different retrieval request.",
        )
    if entry is None:
        entry = {"fp": fingerprint, "count": 0}
        _inflight_retrievals[inflight_key] = entry
    entry["count"] = int(entry["count"]) + 1

    async def _execute() -> EvidenceResult:
        again = _lookup_cached_retrieval(user_id, payload.paper_id, payload.request_id, fingerprint, db_path=db_key)
        if again is not None:
            return again

        # Validate question length
        if not payload.question.strip() or len(payload.question) > settings.limits.max_question_chars:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Question length exceeds maximum limit of {settings.limits.max_question_chars} characters",
            )

        # Check paper status and owner access
        paper_status = get_paper_status(payload.paper_id, user_id)
        if not paper_status:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Paper not found or unauthorized",
            )

        if not paper_status.lexical_ready:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Paper indexing is still in progress",
            )

        chunks = get_paper_chunks(payload.paper_id, user_id)
        bm25_index = get_bm25_index(payload.paper_id, user_id)
        if not chunks or bm25_index is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Paper indexing is still in progress",
            )

        if mode in ["B2", "B3", "B4"]:
            from backend.app.core.limits import check_budget_or_raise, check_quota_or_raise
            check_budget_or_raise(user_id)
            check_quota_or_raise(user_id, "semantic_retrievals")

        result = await retrieve_hybrid(
            query=payload.question,
            chunks=chunks,
            bm25_index=bm25_index,
            mode=mode,
            top_k=top_k,
            request_id=payload.request_id,
            paper_id=payload.paper_id,
            owner_id=user_id,
        )
        # Strip internal model/provider operation metadata and operational errors from public user responses
        safe_result = EvidenceResult.model_validate(public_payload(result.model_dump(mode="json")))
        serialized = safe_result.model_dump_json()
        policy = cache_policy(db_key)
        stored_body = serialized if len(serialized.encode("utf-8")) <= policy["ssd_budget_bytes"] else ""
        with transaction(db_key) as conn:
            existing = conn.execute(
                "SELECT request_fingerprint, response_json FROM retrieval_requests WHERE owner_id = ? AND request_id = ?",
                (user_id, payload.request_id),
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != fingerprint:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Request ID '{payload.request_id}' has already been used with a different retrieval request.",
                    )
                if not existing["response_json"]:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="This retrieval request has expired. Submit the search with a new request ID.",
                    )
                return EvidenceResult.model_validate_json(existing["response_json"])
            conn.execute(
                "INSERT INTO retrieval_requests (owner_id, request_id, request_fingerprint, response_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, payload.request_id, fingerprint, stored_body, datetime.now(timezone.utc).isoformat()),
            )
        purge_derived_artifacts(db_key)
        return safe_result

    try:
        return await singleflight(("retrieve", db_key, user_id, payload.request_id, fingerprint), _execute)
    finally:
        entry["count"] = int(entry["count"]) - 1
        if entry["count"] <= 0 and _inflight_retrievals.get(inflight_key) is entry:
            _inflight_retrievals.pop(inflight_key, None)
