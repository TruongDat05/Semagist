"""Expose HTTP endpoints to start, inspect, and cancel agent runs.

Register POST /api/v1/agent/runs, GET /api/v1/agent/runs/{run_id}, and
POST /api/v1/agent/runs/{run_id}/cancel. Authenticate the owner and
validate the paper, question, history, and request_id before passing
them to runs.py.

Return HTTP 202 and run_id on start. Polling returns progress or a
result with validated citations, the serving model, and fallback details
when applicable.
"""

import asyncio
import json
import time
from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Request
from pydantic import BaseModel, Field
from fastapi.responses import StreamingResponse
from backend.app.core.public import public_payload
from backend.app.core.security import get_current_user
from backend.app.agent.schemas import AgentRunRequest, AgentRunResponse
from backend.app.agent.runs import (
    create_or_get_run,
    get_run,
    cancel_run,
    register_run_listener,
    unregister_run_listener,
)

router = APIRouter(prefix="/agent", tags=["agent"])


@router.post("/runs", response_model=AgentRunResponse, status_code=status.HTTP_202_ACCEPTED)
async def post_start_run(
    payload: AgentRunRequest,
    request: Request,
    user_id: str = Depends(get_current_user),
) -> AgentRunResponse:
    """Create or resume an agent run. Return HTTP 202 with run status."""
    if len(await request.body()) > 3 * 1024 * 1024:
        raise HTTPException(413, "Question and images exceed the 3 MiB request limit")
    res, is_new, is_conflict = await create_or_get_run(payload, user_id)
    if is_conflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Request ID '{payload.request_id}' has already been used with a different question or paper.",
        )
    return res


@router.get("/runs/{run_id}", response_model=AgentRunResponse)
async def get_run_status(
    run_id: str,
    user_id: str = Depends(get_current_user),
) -> AgentRunResponse:
    """Poll run status and results for the owner."""
    res = get_run(run_id, user_id)
    if not res:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Run not found or unauthorized",
        )
    return res


@router.get("/runs/{run_id}/events")
async def get_run_events(
    run_id: str,
    user_id: str = Depends(get_current_user),
    request: Request = None,
):
    """Stream real-time agent execution events, activity states, and answer text deltas."""
    run = get_run(run_id, user_id)
    if not run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Run not found or unauthorized",
        )

    terminal_states = {"completed", "partial", "evidence_only", "cancelled", "failed", "refused", "needs_clarification"}
    sse_headers = {
        "Cache-Control": "no-store, no-cache, no-transform",
        "Pragma": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }

    if run.status.value in terminal_states:
        async def terminal_generator():
            done_ev = public_payload({"type": "done", **run.model_dump(mode="json")})
            yield f"data: {json.dumps(done_ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(terminal_generator(), media_type="text/event-stream", headers=sse_headers)

    q, history = register_run_listener(user_id, run_id)

    async def event_generator():
        try:
            # Close the race window if the run reached a terminal state while registering.
            current = get_run(run_id, user_id)
            if current and current.status.value in terminal_states:
                done_ev = public_payload({"type": "done", **current.model_dump(mode="json")})
                yield f"data: {json.dumps(done_ev, ensure_ascii=False)}\n\n"
                return

            # Yield bounded sanitized history without replaying raw unverified draft deltas.
            for ev in history:
                if ev.get("type") == "delta":
                    continue
                safe_ev = public_payload(ev)
                yield f"data: {json.dumps(safe_ev, ensure_ascii=False)}\n\n"
                if safe_ev.get("type") in ("done", "error") or safe_ev.get("status") in terminal_states:
                    return

            while True:
                if request is not None and await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=12.0)
                    if ev.get('type') == 'resync':
                        current = get_run(run_id, user_id)
                        if current and current.status.value in terminal_states:
                            done_ev = public_payload({'type': 'done', **current.model_dump(mode='json')})
                            yield f"data: {json.dumps(done_ev, ensure_ascii=False)}\n\n"
                        elif current:
                            resync_ev = public_payload({'type': 'resync', **current.model_dump(mode='json')})
                            yield f"data: {json.dumps(resync_ev, ensure_ascii=False)}\n\n"
                        break
                    safe_ev = public_payload(ev)
                    yield f"data: {json.dumps(safe_ev, ensure_ascii=False)}\n\n"
                    if safe_ev.get("type") in ("done", "error") or safe_ev.get("status") in terminal_states:
                        break
                except asyncio.TimeoutError:
                    # Keep-alive heartbeat comment
                    yield ": keep-alive\n\n"
                    # Check if run has finished in database
                    current = get_run(run_id, user_id)
                    if current and current.status.value in terminal_states:
                        done_ev = public_payload({"type": "done", **current.model_dump(mode="json")})
                        yield f"data: {json.dumps(done_ev, ensure_ascii=False)}\n\n"
                        break
        finally:
            unregister_run_listener(user_id, run_id, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=sse_headers,
    )


@router.post("/runs/{run_id}/cancel", response_model=AgentRunResponse)
async def post_cancel_run(
    run_id: str,
    user_id: str = Depends(get_current_user),
) -> AgentRunResponse:
    """Cancel an active agent run."""
    from backend.app.agent.runs import _active_run_tasks
    task = _active_run_tasks.get((user_id, run_id))
    res = cancel_run(run_id, user_id)
    if not res:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Run not found or unauthorized",
        )
    if task:
        try:
            await task
        except asyncio.CancelledError:
            pass
    return get_run(run_id, user_id)


@router.get("/chats/{chat_id}")
async def get_chat(chat_id: str, user_id: str = Depends(get_current_user)):
    from backend.app.agent.runs import get_chat_state
    result = get_chat_state(chat_id, user_id)
    if not result:
        raise HTTPException(404, "Chat not found or unauthorized")
    return result


class RunFeedbackBody(BaseModel):
    vote: Optional[Literal['like', 'dislike']] = None
    comment: str = Field(default="", max_length=2000)


@router.post("/runs/{run_id}/feedback")
async def post_run_feedback(
    run_id: str,
    body: RunFeedbackBody,
    user_id: str = Depends(get_current_user),
):
    """Record or clear a user's Like / Dislike feedback vote on a specific agent answer."""
    from backend.app.core.db import get_connection, transaction
    now = time.time()
    conn = get_connection()
    run_row = conn.execute(
        "SELECT 1 FROM runs WHERE run_id = ? AND owner_id = ?",
        (run_id, user_id),
    ).fetchone()
    if not run_row:
        raise HTTPException(status_code=404, detail="Run not found or unauthorized")

    with transaction() as tx:
        existing = tx.execute(
            "SELECT id FROM user_feedback WHERE run_id = ? AND owner_id = ? AND vote IN ('like', 'dislike') ORDER BY id DESC LIMIT 1",
            (run_id, user_id),
        ).fetchone()
        if body.vote is None:
            tx.execute(
                "DELETE FROM user_feedback WHERE run_id = ? AND owner_id = ? AND vote IN ('like', 'dislike')",
                (run_id, user_id),
            )
            return {"run_id": run_id, "vote": None, "comment": "", "updated_at": now}

        rating = 5 if body.vote == "like" else 1
        comment = body.comment.strip()
        if existing:
            tx.execute(
                "UPDATE user_feedback SET vote = ?, rating = ?, comment = ?, updated_at = ? WHERE id = ?",
                (body.vote, rating, comment, now, existing["id"]),
            )
        else:
            tx.execute(
                "INSERT INTO user_feedback(owner_id, run_id, rating, comment, vote, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                (user_id, run_id, rating, comment, body.vote, now, now),
            )
    return {"run_id": run_id, "vote": body.vote, "comment": comment, "updated_at": now}
