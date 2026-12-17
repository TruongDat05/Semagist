"""Authenticated arXiv discovery and Reader access."""

import asyncio
import json
from contextlib import suppress
from datetime import date
from typing import Literal

from urllib.parse import unquote, urljoin, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from backend.app.catalog import (
    CATEGORY_IDS,
    CatalogPage,
    CatalogPaper,
    RecheckResponse,
    discover,
    get_catalog_paper,
    recheck_html_availability,
)
from backend.app.catalog_reader import ReaderDocument, get_reader
from backend.app.core.http import http_session
from backend.app.core.security import get_current_user, require_product_access, security_scheme
from backend.app.research_metadata import sources
from backend.app.research_metadata.scope import website_fields

_ALLOWED_FIGURE_IMAGE_HOSTS = frozenset({"arxiv.org", "www.arxiv.org", "static.arxiv.org", "export.arxiv.org"})
_MAX_FIGURE_IMAGE_BYTES = 8 * 1024 * 1024


def _validate_arxiv_image_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    parsed = urlsplit(cleaned)
    path = unquote(parsed.path or "")
    if (
        parsed.scheme != "https"
        or (parsed.hostname or "").lower() not in _ALLOWED_FIGURE_IMAGE_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or not path
        or any(segment in {".", ".."} for segment in path.split("/"))
    ):
        raise HTTPException(400, "Only official arXiv HTTPS image URLs are supported.")
    return cleaned

router = APIRouter(prefix="/catalog", tags=["catalog"], dependencies=[Depends(require_product_access)])


@router.get("/fields")
async def fields(stem: bool = False):
    return {"fields": website_fields(stem), "source": "https://arxiv.org/category_taxonomy"}


@router.get("/papers", response_model=CatalogPage)
async def papers(
    request: Request,
    response: Response,
    stem: bool = False,
    intro: bool = False,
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
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "The start date must be before the end date.")
    if stem and sources.enabled("STEM"):
        response.headers["Cache-Control"] = "private, no-store"
        owner = await get_current_user(await security_scheme(request))
        return await sources.catalog_page(
            owner, q.strip(), selected, sort, date_from, date_to, cursor, page_size, intro,
        )
    if set(selected) - CATEGORY_IDS:
        raise HTTPException(422, "Choose a valid CS/AI category from the field list.")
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
            yield json.dumps({"type": "progress", "phase": "queued", "message": "Preparing search"}) + "\n"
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


@router.get("/figure-image")
async def figure_image(url: str = Query(..., max_length=2048)) -> Response:
    """Same-origin proxy for official arXiv figure images so canvas export never taints."""
    target = _validate_arxiv_image_url(url)
    from backend.app import policy
    edition = policy.figure(target)
    async with http_session() as client:
        for _ in range(3):
            async with client.stream("GET", target, timeout=15, follow_redirects=False) as res:
                if res.status_code in {301, 302, 303, 307, 308}:
                    location = res.headers.get("location")
                    if not location:
                        raise HTTPException(502, "arXiv image redirect missing Location.")
                    target = _validate_arxiv_image_url(urljoin(target, location))
                    if policy.figure(target) != edition:
                        raise HTTPException(403, "figure_edition_mismatch")
                    continue
                if res.status_code != 200:
                    raise HTTPException(502, f"Unable to fetch arXiv figure image (HTTP {res.status_code}).")
                content_type = (res.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                if not content_type.startswith("image/"):
                    raise HTTPException(422, "Requested arXiv asset is not an image.")
                data = bytearray()
                async for chunk in res.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > _MAX_FIGURE_IMAGE_BYTES:
                        raise HTTPException(413, "Figure image exceeds the 8 MiB limit.")
                policy.figure(target)
                return Response(
                    content=bytes(data),
                    media_type=content_type,
                    headers={
                        "Cache-Control": "private, no-store",
                        "X-Content-Type-Options": "nosniff",
                    },
                )
    raise HTTPException(502, "Too many redirects while fetching arXiv figure image.")


class RecheckRequest(BaseModel):
    paper_ids: list[str] = Field(min_length=1, max_length=20)


@router.post("/recheck", response_model=RecheckResponse)
async def recheck(body: RecheckRequest) -> RecheckResponse:
    return await recheck_html_availability(body.paper_ids)


@router.get("/papers/{paper_id:path}/reader", response_model=ReaderDocument)
async def reader(paper_id: str) -> ReaderDocument:
    return await get_reader(paper_id)


@router.get("/papers/{paper_id:path}", response_model=CatalogPaper)
async def paper(paper_id: str) -> CatalogPaper:
    return await get_catalog_paper(paper_id)
