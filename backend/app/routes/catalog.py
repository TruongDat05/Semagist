"""Public, read-only discovery of official arXiv CS/AI HTML editions."""

import asyncio
import json
from contextlib import suppress
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from backend.app.catalog import CATEGORIES, CATEGORY_IDS, CatalogPage, CatalogPaper, discover, get_catalog_paper
from backend.app.catalog_reader import ReaderDocument, get_reader
from backend.app.core.security import require_product_access

router = APIRouter(prefix="/catalog", tags=["catalog"], dependencies=[Depends(require_product_access)])


@router.get("/fields")
async def fields():
    return {"fields": CATEGORIES, "source": "https://arxiv.org/category_taxonomy"}


@router.get("/papers", response_model=CatalogPage)
async def papers(
    q: str = Query(default="", max_length=240),
    fields: str = Query(default="", max_length=512),
    sort: Literal["newest", "oldest", "relevance"] = "newest",
    date_from: date | None = None,
    date_to: date | None = None,
    cursor: str | None = Query(default=None, max_length=1024),
    page_size: int = Query(default=12, ge=1, le=20),
    stream: bool = False,
) -> CatalogPage:
    selected = sorted({field.strip() for field in fields.split(",") if field.strip()})
    if set(selected) - CATEGORY_IDS:
        raise HTTPException(422, "Choose a valid CS/AI category from the field list.")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "The start date must be before the end date.")
    if not stream:
        return await discover(q.strip(), selected, sort, date_from, date_to, cursor, page_size)

    async def events():
        queue: asyncio.Queue = asyncio.Queue(maxsize=32)
        async def run():
            try:
                page = await discover(q.strip(), selected, sort, date_from, date_to, cursor, page_size, progress=queue.put)
                await queue.put({"type": "result", "page": page.model_dump()})
            except HTTPException as exc:
                await queue.put({"type": "error", "status": exc.status_code, "detail": exc.detail})
            except Exception:
                await queue.put({"type": "error", "status": 500, "detail": "Unable to complete source verification. Please retry."})
        task = asyncio.create_task(run())
        try:
            yield json.dumps({"type": "progress", "phase": "queued", "message": "Connecting to arXiv"}) + "\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=10)
                except asyncio.TimeoutError:
                    event = {"type": "heartbeat"}
                yield json.dumps(event) + "\n"
                if event["type"] in {"result", "error"}:
                    break
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store, no-cache, no-transform", "X-Accel-Buffering": "no"})


@router.get("/papers/{paper_id:path}/reader", response_model=ReaderDocument)
async def reader(paper_id: str) -> ReaderDocument:
    return await get_reader(paper_id)


@router.get("/papers/{paper_id:path}", response_model=CatalogPaper)
async def paper(paper_id: str) -> CatalogPaper:
    return await get_catalog_paper(paper_id)
