"""Opt-in metadata discovery and edition actions."""

import asyncio
from datetime import date
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from backend.app import catalog, policy
from backend.app.policy import arxiv
from backend.app.research_metadata import overview as abstract_ai
from backend.app.core.db import get_connection, transaction
from backend.app.core.security import (
    get_current_user,
    require_admin,
    require_product_access,
)
from backend.app.research_metadata import (
    citations,
    evidence,
    feed,
    library,
    sources,
    store,
)
from backend.app.research_metadata.schemas import CODES, GROUPS


def active(response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    if not sources.enabled("STEM"):
        raise HTTPException(404, "disabled")


router = APIRouter(
    dependencies=[
        Depends(active),
        Depends(require_product_access),
        Depends(get_current_user),
    ]
)


@router.get("/discovery/taxonomy")
def taxonomy():
    return GROUPS


@router.get("/discovery/sources")
def capabilities():
    return {
        "sources": sources.providers(),
        "cc_reader": arxiv.enabled(),
        "workspace_reader": arxiv.workspace_enabled(),
        "overview_ai": abstract_ai.available(),
        **{
            name: sources.enabled("STEM_" + name.upper())
            for name in (
                "library",
                "import",
                "feed",
                "overview",
                "resources",
                "reviews",
            )
        },
    }


def access(item):
    edition = item.version.external_id
    if item.record.source == "arxiv":
        item.access = {
            a: policy.decide(edition, a)
            for a in (
                "reader",
                "fetch",
                "cache",
                "parse",
                "figure",
                "quote",
                "ai",
                "external",
            )
        }
    return item


def version(id):
    item = store.read(id)
    if not item:
        raise HTTPException(404, "unknown_version")
    return access(item)


def _corroboration_keys(item) -> list[str]:
    """Strong normalized external IDs used only for deduplicating combined search hits."""
    from backend.app.research_metadata.schemas import doi as normalize_doi

    keys: list[str] = []
    raw_doi = item.record.ids.get("doi")
    if isinstance(raw_doi, str) and raw_doi.strip():
        try:
            keys.append("doi:" + normalize_doi(raw_doi))
        except ValueError:
            pass
    if item.record.source == "arxiv":
        base = re.sub(r"v\d+$", "", item.version.external_id)
        keys.append("arxiv:" + base.lower())
    elif isinstance(raw_doi, str):
        m = re.search(r"10\.48550/arxiv\.([^\s/?#]+)", raw_doi, re.I)
        if m:
            keys.append("arxiv:" + re.sub(r"v\d+$", "", m.group(1)).lower())
    return keys


@router.get("/discovery/search")
async def discover(
    q: str = Query("", max_length=240),
    field: str = "",
    source: Literal["arxiv", "openalex", "combined"] = "arxiv",
    mode: Literal["all", "ti", "au"] = "all",
    sort: Literal["relevance", "newest", "oldest"] = "relevance",
    date_from: date | None = None,
    date_to: date | None = None,
    offset: int = Query(0, ge=0, le=9980, multiple_of=20),
    owner: str = Depends(get_current_user),
):
    from backend.app import catalog as arxiv_catalog

    q = q.strip()
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "invalid_date_range")
    if (field and field not in CODES) or (not field and not q):
        raise HTTPException(422, "invalid_query")
    if q and not arxiv_catalog.identifier_query(q) and not re.search(r"\w", q):
        raise HTTPException(422, "invalid_query")
    names = ["arxiv", "openalex"] if source == "combined" else [source]
    if source != "arxiv" and (field or mode != "all"):
        raise HTTPException(422, "unsupported_filter")

    pages = {name: {} for name in names}

    async def fetch(name):
        if name not in sources.providers():
            return "unsupported", []
        return await sources.search(
            name,
            q,
            owner,
            field,
            mode,
            offset,
            sort=sort,
            lower=date_from if name == "arxiv" else None,
            upper=date_to if name == "arxiv" else None,
            page_info=pages[name],
        )

    batches = await asyncio.gather(*(fetch(n) for n in names))
    statuses = {}
    ranked: dict[str, tuple[float, int, object]] = {}
    corroborated: dict[str, str] = {}
    order = 0
    norm_q = catalog.normalized_title(q) if q else ""
    for name, (status, items) in zip(names, batches):
        statuses[name] = status
        for rank, item in enumerate(items, 1):
            if pages[name].get("cache_status") == "live" or not store.read(item.version.id):
                store.register(item)
            score = 1 / (60 + rank) + int(
                bool(norm_q) and catalog.normalized_title(item.title) == norm_q
            )
            keys = _corroboration_keys(item)
            existing_key = next((corroborated[k] for k in keys if k in corroborated), None)
            target_key = existing_key or item.work_id
            if target_key in ranked:
                prev_score, prev_order, prev_item = ranked[target_key]
                # Enrich arXiv card with OpenAlex citation count when corroborated by strong ID/DOI.
                if (
                    prev_item.record.source == "arxiv"
                    and item.record.source == "openalex"
                    and prev_item.cited_by_count is None
                    and item.cited_by_count is not None
                ):
                    prev_item.cited_by_count = item.cited_by_count
                    prev_item.updated_date = item.updated_date
                ranked[target_key] = (prev_score + score, prev_order, prev_item)
            else:
                ranked[target_key] = (score, order, access(item))
                order += 1
            for k in keys:
                corroborated.setdefault(k, target_key)
    preserve_order = source != "combined" and sort in ("newest", "oldest")
    ordered_items = [
        item
        for _, _, item in sorted(
            ranked.values(),
            key=(lambda triple: triple[1]) if preserve_order else (lambda triple: (-triple[0], triple[1])),
        )
    ]
    return {
        "items": ordered_items,
        "source_status": statuses,
        "partial": any(s not in ("success", "empty") for s in statuses.values()),
        "next_offset": offset + 20
        if any(len(items) == 20 for _, items in batches) and offset < 9980
        else None,
    }


@router.get("/works/{id}")
@router.get("/works/{id}/versions")
def editions(id: str):
    rows = (
        get_connection()
        .execute(
            "SELECT id FROM work_versions WHERE work_id=? ORDER BY external_id DESC, observed_at DESC",
            (id,),
        )
        .fetchall()
    )
    if not rows:
        raise HTTPException(404, "unknown_work")
    return [version(row[0]) for row in rows]


@router.get("/versions/{id}/access")
def permissions(id: str):
    return version(id).access


class Resolve(BaseModel):
    doi: str = Field(min_length=5, max_length=512)


@router.post("/imports/doi/resolve")
async def preview(body: Resolve, owner: str = Depends(get_current_user)):
    from backend.app.research_metadata.schemas import doi, identifier

    try:
        key = doi(body.doi)
    except ValueError:
        raise HTTPException(422, "invalid_doi")
    existing = store.read(identifier("v_", "crossref:" + key))
    if existing:
        return existing
    if "crossref" not in sources.providers():
        raise HTTPException(403, "unsupported")
    status, items = await sources.search("crossref", key, owner)
    if not items:
        raise HTTPException(
            {"not_found": 404, "rate_limited": 429, "invalid_response": 502}.get(
                status, 503
            ),
            status,
        )
    store.register(items[0])
    return items[0]


@router.get("/versions/{id}/citation", response_class=PlainTextResponse)
@router.get("/versions/{id}/export", response_class=PlainTextResponse)
def export(id: str, format: Literal["plain", "apa", "ieee", "mla", "bibtex", "ris"] = "plain"):
    return citations.render(version(id), format)


@router.get("/works/{id}/resources")
async def resources(id: str, discover: bool = False):
    if not sources.enabled("STEM_RESOURCES"):
        raise HTTPException(404, "disabled")
    items = editions(id)
    found = [link for item in items for link in evidence.links(item, False)]
    if discover and items:
        from backend.app.research_metadata.previews import discover_public_resources

        seen = {link["url"].casefold() for link in found}
        for extra in await discover_public_resources(items[0]):
            if extra["url"].casefold() not in seen:
                seen.add(extra["url"].casefold())
                found.append(extra)
    return found


@router.get("/works/{id}/reviews")
def forums(id: str):
    if not sources.enabled("STEM_REVIEWS"):
        raise HTTPException(404, "disabled")
    return [link for item in editions(id) for link in evidence.links(item, True)]


class Preview(BaseModel):
    url: str = Field(max_length=500)
    forum: bool = False


@router.post("/versions/{id}/link-preview")
async def link_preview(id: str, body: Preview):
    from backend.app.research_metadata.previews import preview

    if not sources.enabled("STEM_REVIEWS" if body.forum else "STEM_RESOURCES"):
        raise HTTPException(404, "disabled")
    return await preview(version(id), body.url, body.forum)


@router.post("/versions/{id}/overviews")
async def overview(id: str, sections: bool = False):
    if not sources.enabled("STEM_OVERVIEW"):
        raise HTTPException(404, "disabled")
    item = version(id)
    doc = None
    if sections:
        policy.require(item.version.external_id, "quote")
        try:
            doc = await read_edition(id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            doc = None
        if doc is not None:
            policy.require(item.version.external_id, "quote")
    return evidence.overview(item, doc)


@router.post("/versions/{id}/abstract-overview")
async def abstract_overview(id: str, owner: str = Depends(get_current_user)):
    if not abstract_ai.available():
        raise HTTPException(404, "disabled")
    return await abstract_ai.summarize(version(id), owner)


@router.get("/works/{id}/{edge}")
async def graph(
    id: str,
    edge: Literal["references", "citations", "related"],
    offset: int = Query(0, ge=0, le=9980, multiple_of=20),
    owner: str = Depends(get_current_user),
):
    import re

    item = editions(id)[0]
    if item.record.source != "openalex" or "openalex" not in sources.providers():
        raise HTTPException(403, "unsupported")
    if edge == "citations":
        status, items = await sources.search(
            "openalex", item.version.external_id, owner, mode="cites", offset=offset
        )
    else:
        ids = [
            value.split("/")[-1] for value in getattr(item, edge)[offset : offset + 20]
        ]
        if any(not re.fullmatch("W[0-9]+", key) for key in ids):
            raise HTTPException(502, "invalid_response")
        status, items = (
            await sources.search("openalex", "|".join(ids), owner, mode="ids")
            if ids
            else ("empty", [])
        )
        items = [i for i in items if i.version.external_id in ids]
    for i in items:
        store.register(i)
    return {"relation": edge, "status": status, "items": items}


def library_owner(owner: str = Depends(get_current_user)):
    if not sources.enabled("STEM_LIBRARY"):
        raise HTTPException(404, "disabled")
    return owner


@router.post("/library/sync")
def save(command: library.Command, owner: str = Depends(library_owner)):
    return library.apply(owner, command)


@router.get("/library/changes")
def changes(since: int = Query(0, ge=0, le=2**53), owner: str = Depends(library_owner)):
    return library.changes(owner, since)


@router.get("/library/items")
def saved(
    owner: str = Depends(library_owner),
    include_deleted: bool = False,
    offset: int = Query(0, ge=0, le=1000000),
):
    import json

    rows = get_connection().execute(
        """SELECT i.*, s.scroll_ratio FROM library_items i
        LEFT JOIN legacy_paper_mappings m ON m.version_id=i.version_id
        LEFT JOIN reading_states s ON s.owner_id=i.owner AND s.paper_key=m.paper_key
        WHERE i.owner=? AND (i.deleted=0 OR ?)
        ORDER BY i.saved_at DESC, i.version_id LIMIT 100 OFFSET ?""",
        (owner, include_deleted, offset),
    )
    return [
        {
            "item": version(row["version_id"]),
            "revision": row["revision"],
            "deleted": bool(row["deleted"]),
            "tags": json.loads(row["tags"]),
            "status": row["status"],
            "saved_at": row["saved_at"],
            "collection": row["collection"],
            "scroll_ratio": row["scroll_ratio"],
        }
        for row in rows
    ]


@router.get("/versions/{id}/reader")
async def read_edition(id: str):
    from backend.app.catalog_reader import get_reader

    item = version(id)
    if item.record.source != "arxiv" or (
        not item.version.html and not arxiv.enabled() and not arxiv.workspace_enabled()
    ):
        raise HTTPException(403, "no_reader")
    return await get_reader(item.version.external_id)


def subscriber(owner: str = Depends(get_current_user)):
    if not sources.enabled("STEM_FEED"):
        raise HTTPException(404, "disabled")
    return owner


class Follow(BaseModel):
    query: str = Field(min_length=1, max_length=240)


@router.get("/saved-searches")
def follows(owner: str = Depends(subscriber)):
    return feed.subscriptions(owner)


@router.post("/saved-searches")
def follow(body: Follow, owner: str = Depends(subscriber)):
    return feed.follow(owner, body.query)


@router.delete("/saved-searches/{id}")
def unfollow(id: str, owner: str = Depends(subscriber)):
    with transaction() as db:
        db.execute("DELETE FROM saved_searches WHERE owner=? AND id=?", (owner, id))
    return {"subscribed": False}


@router.post("/feed/refresh")
async def refresh(owner: str = Depends(subscriber)):
    return await feed.refresh(owner)


@router.get("/feed")
def events(owner: str = Depends(subscriber)):
    return [{**r, "item": version(r["version_id"])} for r in feed.events(owner)]


@router.post("/feed/{id}/dismiss")
def dismiss(id: str, owner: str = Depends(subscriber)):
    with transaction() as db:
        db.execute(
            "UPDATE feed_items SET dismissed=1 WHERE owner=? AND id=?", (owner, id)
        )
    return {"dismissed": True}


@router.get("/versions/{id}/progress")
def position(id: str, owner: str = Depends(library_owner)):
    return library.progress(owner, version(id))


@router.put("/versions/{id}/progress")
def update_position(
    id: str, change: library.Position, owner: str = Depends(library_owner)
):
    return library.progress(owner, version(id), change)


def importer(owner: str = Depends(library_owner)):
    if not sources.enabled("STEM_IMPORT"):
        raise HTTPException(404, "disabled")
    return owner


@router.post("/library/import/preview")
def inspect_batch(batch: library.Batch, owner: str = Depends(importer)):
    return library.reconcile(owner, batch)


@router.post("/library/import")
def import_batch(batch: library.Batch, owner: str = Depends(importer)):
    return library.reconcile(owner, batch, True)


@router.post("/imports/doi/confirm")
def confirm_doi(command: library.Command, owner: str = Depends(library_owner)):
    if version(command.version_id).record.source != "crossref" or command.deleted:
        raise HTTPException(422, "invalid_import")
    return library.apply(owner, command)


@router.get("/admin/operations/stem", dependencies=[Depends(require_admin)])
def source_health():
    import time

    now = time.time()
    db = get_connection()
    return {
        "sources": sources.providers(),
        "quota": [
            {
                "source": r["source"],
                "attempts_today": r["attempts"] if r["day"] == int(now // 86400) else 0,
                "retry_seconds": max(0, r["until"] - now),
            }
            for r in db.execute("SELECT * FROM stem_quota")
        ],
        "expired_grants": db.execute(
            "SELECT COUNT(*) FROM rights_observations WHERE expires<=?", (now,)
        ).fetchone()[0],
    }
