"""Bounded private searches. Only normalized public records enter the registry."""

import asyncio
import logging
import os
import re
import sqlite3
import time
from datetime import UTC, datetime
from contextlib import asynccontextmanager
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from backend.app import catalog
from backend.app.cache.runtime import DerivedCache, singleflight
from backend.app.core.config import get_settings
from backend.app.core.db import transaction
from backend.app.core.http import http_session, retry_delay
from backend.app.retrieval.arxiv_gateway import gateway

from .schemas import atom, crossref, doi, identifier, openalex

cache = DerivedCache("private-stem", max_entries=256, max_bytes=16 * 1024**2, ttl=300)
API = "https://export.arxiv.org/api/query"


class PrivateMetadataLog(logging.Filter):
    """Suppress HTTPX request lines containing provider keys and private queries."""

    def filter(self, record):
        return not any(
            host in record.getMessage()
            for host in (
                "api.openalex.org",
                "api.crossref.org",
                "api.github.com",
                "huggingface.co/api/",
                "api2.openreview.net",
                "export.arxiv.org/api/query",
            )
        )


logging.getLogger("httpx").addFilter(PrivateMetadataLog())


def enabled(name):
    return os.getenv("SEMAGIST_" + name, "").lower() == "true"


def providers():
    names = ["arxiv"]
    public_access = get_settings().app.environment in {"development", "beta"}
    if enabled("OPENALEX") and (os.getenv("OPENALEX_API_KEY") or public_access):
        names.append("openalex")
    if enabled("CROSSREF") and (os.getenv("CROSSREF_MAILTO") or public_access):
        names.append("crossref")
    return names


@asynccontextmanager
async def slot(source):
    if source == "arxiv":
        async with gateway().slot(API):
            yield
        return
    # One in flight per application DB. Reserve before dispatch, including failures.
    now = time.time()
    with transaction() as db:
        row = db.execute(
            "SELECT * FROM stem_quota WHERE source=?", (source,)
        ).fetchone()
        day = int(now // 86400)
        count = row["attempts"] if row and row["day"] == day else 0
        if row and row["until"] > now:
            raise HTTPException(429)
        if source in ("github", "huggingface", "openreview") and count >= 50:
            raise HTTPException(429, "metadata_daily_limit")
        if source == "abstract-overview" and count >= 20:
            raise HTTPException(429, "overview_daily_limit")
        if source == "openalex":
            try:
                configured_cap = int(os.getenv("OPENALEX_DAILY_REQUESTS", "0"))
            except ValueError:
                configured_cap = 0
            hard_cap = 500 if os.getenv("OPENALEX_API_KEY") else 100
            if count >= min(hard_cap, max(0, configured_cap)):
                raise HTTPException(402)
        db.execute(
            "INSERT OR REPLACE INTO stem_quota VALUES(?,?,?,?)",
            (source, now + 30, day, count + 1),
        )
    try:
        yield
    finally:
        cooldown = 1.0 if source == "abstract-overview" else 0.15
        with transaction() as db:
            db.execute(
                "UPDATE stem_quota SET until=? WHERE source=? AND until=?",
                (time.time() + cooldown, source, now + 30),
            )


async def request(source, url, params):
    read_timeout = 24.0 if source == "arxiv" else 12.0
    total_timeout = 32.0 if source == "arxiv" else 15.0
    async with (
        asyncio.timeout(total_timeout),
        slot(source),
        http_session() as client,
        client.stream(
            "GET", url, params=params, follow_redirects=False,
            timeout=httpx.Timeout(read_timeout, connect=6.0),
            headers={"Accept-Encoding": "gzip, deflate", "User-Agent": "Semagist/1.0 (research metadata)"},
        ) as response,
    ):
        delay = retry_delay(response, 0, 3600)
        if source == "arxiv":
            gateway().response(API, response.status_code, delay)
        elif response.status_code in (429, 503):
            backoff = max(min(delay or 60, 3600), 15)
            with transaction() as db:
                db.execute(
                    "UPDATE stem_quota SET until=? WHERE source=?",
                    (time.time() + backoff, source),
                )
        elif response.status_code == 403:
            # A 403 on a single private/gated preview URL should not lock out the whole provider
            # unless the provider explicitly reports an exhausted rate limit.
            rate_exhausted = response.headers.get("x-ratelimit-remaining") == "0"
            if source not in ("github", "huggingface", "openreview") or rate_exhausted:
                reset_at = 0.0
                try:
                    raw_reset = float(response.headers.get("x-ratelimit-reset", "0"))
                    if raw_reset > time.time():
                        reset_at = min(raw_reset - time.time(), 3600.0)
                except ValueError:
                    reset_at = 0.0
                backoff = max(delay or reset_at or 60, 15)
                with transaction() as db:
                    db.execute(
                        "UPDATE stem_quota SET until=? WHERE source=?",
                        (time.time() + backoff, source),
                    )
        response.raise_for_status()
        buf = bytearray()
        async for chunk in response.aiter_bytes():
            buf.extend(chunk)
            if len(buf) > 4 * 1024**2:
                raise ValueError("response_too_large")
        return bytes(buf)


_QUERY_STOPWORDS = frozenset(
    "a an the of for in on to with and or by from is are be as at via using based into their this that".split()
)
_TOPIC_SURVEY_WORDS = frozenset(
    "survey surveys tutorial review introduction introductory overview primer roadmap benchmark".split()
)

_SWR_INFLIGHT: set[str] = set()
_SWR_TASKS: set[asyncio.Task] = set()


def _normalize_arxiv_query(q: str) -> str:
    return " ".join((q or "").strip().lower().split())


def _normalize_arxiv_field(field: str) -> str:
    if not field:
        return ""
    return ",".join(sorted({part.strip() for part in field.split(",") if part.strip()}))


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _arxiv_cache_ttls(q: str, sort: str) -> tuple[float, float]:
    """Return (fresh_ttl_seconds, stale_ttl_seconds) for public arXiv search pages."""
    is_newest_feed = (sort == "newest") or (not q.strip() and sort == "relevance")
    if is_newest_feed:
        fresh = _env_float("ARXIV_NEWEST_CACHE_TTL_SECONDS", 1200.0)   # 20 min
        stale = _env_float("ARXIV_NEWEST_STALE_TTL_SECONDS", 86400.0)  # 24 h
        return max(60.0, fresh), max(fresh, stale)
    fresh = _env_float("ARXIV_SEARCH_CACHE_TTL_SECONDS", 21600.0)      # 6 h
    stale = _env_float("ARXIV_SEARCH_STALE_TTL_SECONDS", 604800.0)     # 7 d
    return max(60.0, fresh), max(fresh, stale)


def public_arxiv_cache_key(
    q: str,
    field: str,
    mode: str,
    offset: int,
    *,
    sort: str = "relevance",
    lower=None,
    upper=None,
    size: int = 20,
    intro: bool = False,
) -> str:
    """Owner-independent canonical hash key for public arXiv search metadata."""
    canonical = (
        _normalize_arxiv_query(q),
        _normalize_arxiv_field(field),
        mode,
        int(offset),
        sort,
        lower.isoformat() if lower else "",
        upper.isoformat() if upper else "",
        int(size),
        bool(intro),
        "arxiv-pub-v3",
    )
    return identifier("arxpub_", repr(canonical))


def _serialize_items(items, fetched_at: str) -> str:
    import json

    return json.dumps(
        {
            "fetched_at": fetched_at,
            "items": [item.model_dump(mode="json", exclude={"access"}) for item in items],
        },
        ensure_ascii=False,
    )


def _deserialize_items(payload: str, fallback_fetched_at: float | None = None):
    import json
    from .schemas import ResearchWorkSummary

    data = json.loads(payload)
    items = [ResearchWorkSummary.model_validate(row) for row in data.get("items", [])]
    fallback = (
        datetime.fromtimestamp(fallback_fetched_at, UTC).isoformat()
        if fallback_fetched_at is not None
        else datetime.now(UTC).isoformat()
    )
    fetched_at = str(data.get("fetched_at") or fallback)
    return items, fetched_at


def _rank_arxiv_items(items, q: str):
    """Deterministically lift exact title, phrase, concise title, and author matches."""
    norm_q = catalog.normalized_title(q)
    if not norm_q:
        return items
    q_tokens = set(norm_q.split())
    content_tokens = q_tokens - _QUERY_STOPWORDS or q_tokens

    def score(pair):
        idx, item = pair
        norm_title = catalog.normalized_title(item.title)
        title_tokens = set(norm_title.split())
        exact = 1 if norm_title == norm_q else 0
        starts = 1 if norm_title.startswith(norm_q) else 0
        contains = 1 if norm_q in norm_title else 0
        content_hits = len(content_tokens & title_tokens)
        all_hits = len(q_tokens & title_tokens)
        extra_title_words = max(0, len(title_tokens - q_tokens))
        author_match = 1 if catalog.matches_author_name(item.authors, q) else 0
        # Prefer exact title -> phrase in concise title -> high content-word coverage -> author -> upstream rank.
        return (
            -exact,
            -(starts and extra_title_words <= 3),
            -contains,
            -content_hits,
            extra_title_words if contains or content_hits == len(content_tokens) else 99,
            -all_hits,
            -author_match,
            idx,
        )

    return [item for _, item in sorted(enumerate(items), key=score)]


def _local_exact_title_matches(q: str, fields: list[str], lower, upper):
    """Instant <5ms lookup for previously observed exact arXiv titles in SQLite."""
    from . import store

    norm_q = catalog.normalized_title(q)
    if len(norm_q.split()) < 2:
        return []
    from backend.app.core.db import get_connection

    rows = get_connection().execute(
        """SELECT v.payload FROM work_versions v
           JOIN research_works w ON w.work_id = v.work_id
           WHERE v.source='arxiv' AND lower(w.title)=?
           ORDER BY v.external_id DESC LIMIT 5""",
        (q.strip().lower(),),
    ).fetchall()
    if not rows:
        # Also catch minor punctuation differences via LIKE prefix on first token.
        first = norm_q.split()[0]
        if len(first) >= 3:
            rows = get_connection().execute(
                """SELECT v.payload FROM work_versions v
                   JOIN research_works w ON w.work_id = v.work_id
                   WHERE v.source='arxiv' AND lower(w.title) LIKE ?
                   ORDER BY v.external_id DESC LIMIT 30""",
                (f"%{first}%",),
            ).fetchall()
    matches = []
    seen_works = set()
    for row in rows:
        try:
            item = store.ResearchWorkSummary.model_validate_json(row["payload"])
        except ValueError:
            continue
        if catalog.normalized_title(item.title) != norm_q:
            continue
        if item.work_id in seen_works:
            continue
        if fields and not set(fields).intersection(item.categories):
            continue
        if lower and (not item.published or item.published[:10] < lower.isoformat()):
            continue
        if upper and (not item.published or item.published[:10] > upper.isoformat()):
            continue
        seen_works.add(item.work_id)
        matches.append(item)
    return matches


async def local_arxiv_search(q, fields=(), *, page_info=None, **options):
    """None requests the caller's upstream fallback. [] is a covered local miss."""
    from .arxiv_sync import read_state
    from .local_index import local_index

    def lookup():
        index = local_index()
        hits = index.search(q, list(fields), **options)
        if hits is not None and page_info is not None:
            with index.db(readonly=True) as conn:
                stamp = read_state(conn)["coverage_completed_at"]
            page_info.update(fetched_at=datetime.fromtimestamp(stamp, UTC).isoformat(), cache_status="cached")
        return hits

    try:
        return await asyncio.to_thread(lookup)
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
        logging.getLogger(__name__).warning("Local arXiv search unavailable, using upstream metadata.")
        return None


async def acquire(source, q, field, mode, offset, *, sort="relevance", lower=None, upper=None, size=20, intro=False):
    import json

    if source == "arxiv":
        exact = catalog.identifier_query(q)
        fields = [f.strip() for f in field.split(",") if f.strip()] if field else []

        if exact:
            params = {"id_list": exact}
            items = atom(await request(source, API, params))
            if any(not catalog.matches_requested_id(i.version.external_id, exact) for i in items):
                raise ValueError("wrong_edition")
            return [
                item for item in items
                if (not fields or set(fields).intersection(item.categories))
                and (not lower or item.published and item.published[:10] >= lower.isoformat())
                and (not upper or item.published and item.published[:10] <= upper.isoformat())
            ]

        terms = [t for t in re.findall(r"[\w.+−-]+", q) if re.search(r"\w", t)][:32]
        base_filters = []
        if fields:
            base_filters.append("(" + " OR ".join("cat:" + code for code in fields) + ")")
        if lower or upper or not (fields or terms):
            start = lower.strftime("%Y%m%d") if lower else "19910101"
            end = (upper or datetime.now(UTC)).strftime("%Y%m%d")
            base_filters.append(f"submittedDate:[{start}0000 TO {end}2359]")
        if not base_filters and not terms:
            raise HTTPException(422)
        effective_sort = "newest" if sort == "relevance" and not terms else sort

        def _filter_items(raw_items):
            return [
                item for item in raw_items
                if (not fields or set(fields).intersection(item.categories))
                and (not lower or item.published and item.published[:10] >= lower.isoformat())
                and (not upper or item.published and item.published[:10] <= upper.isoformat())
            ]

        async def _run_arxiv(extra_filters, req_offset=offset, req_size=size):
            query_filters = [*base_filters, *extra_filters]
            params = {
                "search_query": " AND ".join(query_filters),
                "start": req_offset,
                "max_results": req_size,
                "sortBy": "relevance" if effective_sort == "relevance" else "submittedDate",
                "sortOrder": "ascending" if effective_sort == "oldest" else "descending",
            }
            return _filter_items(atom(await request(source, API, params)))

        if intro and terms:
            topic = [term for term in terms if term.lower() not in _TOPIC_SURVEY_WORDS]
            topic_terms = topic or terms
            intro_clause = "(ti:survey OR ti:introduction OR ti:tutorial OR ti:overview OR ti:primer OR ti:review)"
            hits = await _run_arxiv([f'ti:"{" ".join(topic_terms)}"', intro_clause])
            if hits:
                return _rank_arxiv_items(hits, q)[:size]
            # Fallback only when exact phrase in title returned truly 0 hits (e.g. "agentic RAG survey").
            content_topic = [t for t in topic_terms if t.lower() not in _QUERY_STOPWORDS] or topic_terms
            return _rank_arxiv_items(
                await _run_arxiv([*(f'all:"{w}"' for w in content_topic), intro_clause]),
                q,
            )[:size]

        if mode in ("ti", "au") and terms:
            items = await _run_arxiv([f'{mode}:"{" ".join(terms)}"'])
            return _rank_arxiv_items(items, q) if effective_sort == "relevance" else items

        # Tier 1: Local DB fast recall + single optimized query (only fall back to all: when truly 0 hits).
        local_exact = _local_exact_title_matches(q, fields, lower, upper) if (offset == 0 and len(terms) >= 2) else []
        lower_terms = [t.lower() for t in terms]
        has_survey_intent = any(t in _TOPIC_SURVEY_WORDS for t in lower_terms)

        if offset == 0 and effective_sort == "relevance" and 2 <= len(terms) <= 10 and not has_survey_intent:
            phrase = " ".join(terms)
            try:
                title_hits = await _run_arxiv([f'ti:"{phrase}"'], req_offset=0, req_size=size)
            except (TimeoutError, httpx.HTTPError, HTTPException):
                if local_exact:
                    return _rank_arxiv_items(local_exact, q)[:size]
                raise
            if title_hits:
                merged = {i.version.id: i for i in [*local_exact, *title_hits]}
                return _rank_arxiv_items(list(merged.values()), q)[:size]

        # Single optimized full-metadata query (prunes English glue stopwords when >=2 content terms remain).
        content_terms = [t for t in terms if t.lower() not in _QUERY_STOPWORDS]
        search_terms = content_terms if len(content_terms) >= 2 else terms
        try:
            broad_hits = await _run_arxiv([f'all:"{word}"' for word in search_terms])
        except (TimeoutError, httpx.HTTPError, HTTPException):
            if local_exact:
                return _rank_arxiv_items(local_exact, q)[:size]
            raise
        merged = {i.version.id: i for i in [*local_exact, *broad_hits]}
        result = list(merged.values())
        return _rank_arxiv_items(result, q)[:size] if effective_sort == "relevance" and terms else result[:size]
    if source == "crossref":
        key = doi(q)
        body = await request(
            source,
            "https://api.crossref.org/works/" + quote(key, safe=""),
            {"mailto": address} if (address := os.getenv("CROSSREF_MAILTO")) else {},
        )
        return [crossref(json.loads(body)["message"], key)]
    params = {
        "select": "id,ids,doi,title,display_name,authorships,publication_date,referenced_works,related_works,cited_by_count,updated_date",
        "per_page": 20,
        "page": 1 + offset // 20,
    }
    if key := os.getenv("OPENALEX_API_KEY"):
        params["api_key"] = key
    if mode == "cites":
        params["filter"] = "cites:" + q
    elif mode == "ids":
        params["filter"] = "openalex:" + q
    else:
        params["search"] = q
        if sort == "newest":
            params["sort"] = "publication_date:desc"
        elif sort == "oldest":
            params["sort"] = "publication_date:asc"
    body = await request(source, "https://api.openalex.org/works", params)
    results = json.loads(body)["results"]
    parsed = []
    for row in results:
        try:
            parsed.append(openalex(row))
        except (KeyError, TypeError, ValueError):
            continue
    return parsed


async def search(
    source,
    q,
    owner,
    field="",
    mode="all",
    offset=0,
    *,
    page_info=None,
    force_refresh: bool = False,
    **options,
):
    if source == "arxiv":
        norm_field = _normalize_arxiv_field(field)
        fields_list = [f for f in norm_field.split(",") if f]
        sort_mode = options.get("sort", "relevance")
        hits = await local_arxiv_search(
            q, fields_list, mode=mode, offset=offset, page_info=page_info, **options,
        )
        if hits is not None:
            return ("success" if hits else "empty"), hits

        # Tier 1: Shared owner-independent SQLite public metadata cache + singleflight + SWR.
        pub_key = public_arxiv_cache_key(
            q,
            norm_field,
            mode,
            offset,
            sort=sort_mode,
            lower=options.get("lower"),
            upper=options.get("upper"),
            size=options.get("size", 20),
            intro=options.get("intro", False),
        )
        fresh_ttl, stale_ttl = _arxiv_cache_ttls(q, sort_mode)
        gw = gateway()
        sf_key = (str(gw.path), pub_key)

        async def _fetch_and_store():
            items = await acquire(source, q, norm_field, mode, offset, **options)
            now_ts = time.time()
            fetched_at = datetime.fromtimestamp(now_ts, UTC).isoformat()
            gw.put_public_search(
                pub_key,
                _serialize_items(items, fetched_at),
                now_ts,
                fresh_ttl=fresh_ttl,
                stale_ttl=stale_ttl,
            )
            return items, fetched_at

        def _schedule_swr_refresh():
            swr_id = f"{gw.path}:{pub_key}"
            if swr_id in _SWR_INFLIGHT:
                return
            _SWR_INFLIGHT.add(swr_id)

            async def _bg():
                try:
                    await singleflight(sf_key, _fetch_and_store)
                except Exception:
                    pass
                finally:
                    _SWR_INFLIGHT.discard(swr_id)

            task = asyncio.create_task(_bg())
            _SWR_TASKS.add(task)
            task.add_done_callback(_SWR_TASKS.discard)

        stale_fallback = None
        if not force_refresh:
            cached_row = gw.get_public_search(pub_key)
            if cached_row is not None:
                try:
                    cached_items, cached_fetched_at = _deserialize_items(
                        cached_row["payload"], fallback_fetched_at=cached_row["fetched_at"]
                    )
                    if cached_row["state"] == "fresh":
                        gw.count(API, "cache_hit")
                        if page_info is not None:
                            page_info.update(fetched_at=cached_fetched_at, cache_status="cached")
                        return ("success" if cached_items else "empty"), [
                            item.model_copy(deep=True) for item in cached_items
                        ]
                    # Stale-while-revalidate: serve stale cache immediately (0ms) and refresh quietly.
                    stale_fallback = (cached_items, cached_fetched_at)
                    gw.count(API, "stale_served")
                    _schedule_swr_refresh()
                    if page_info is not None:
                        page_info.update(fetched_at=cached_fetched_at, cache_status="stale")
                    return ("success" if cached_items else "empty"), [
                        item.model_copy(deep=True) for item in cached_items
                    ]
                except ValueError:
                    pass

        async def load_shared():
            if not force_refresh:
                again = gw.get_public_search(pub_key)
                if again is not None and again["state"] == "fresh":
                    items, fetched_at = _deserialize_items(
                        again["payload"], fallback_fetched_at=again["fetched_at"]
                    )
                    gw.count(API, "deduplicated")
                    return items, fetched_at, "cached"
            gw.count(API, "cache_miss")
            items, fetched_at = await _fetch_and_store()
            return items, fetched_at, "live"

        try:
            items, fetched_at, state = await singleflight(sf_key, load_shared)
            if page_info is not None:
                page_info.update(fetched_at=fetched_at, cache_status=state)
            return ("success" if items else "empty"), [
                item.model_copy(deep=True) for item in items
            ]
        except (httpx.HTTPStatusError, HTTPException) as exc:
            if stale_fallback is not None:
                fb_items, fb_at = stale_fallback
                if page_info is not None:
                    page_info.update(fetched_at=fb_at, cache_status="stale")
                return ("success" if fb_items else "empty"), [
                    item.model_copy(deep=True) for item in fb_items
                ]
            status = (
                exc.status_code
                if isinstance(exc, HTTPException)
                else exc.response.status_code
            )
            return {
                402: "budget_exhausted",
                403: "restricted",
                404: "not_found",
                429: "rate_limited",
                422: "invalid_query",
                502: "invalid_response",
            }.get(status, "unavailable"), []
        except (TimeoutError, httpx.HTTPError):
            if stale_fallback is not None:
                fb_items, fb_at = stale_fallback
                if page_info is not None:
                    page_info.update(fetched_at=fb_at, cache_status="stale")
                return ("success" if fb_items else "empty"), [
                    item.model_copy(deep=True) for item in fb_items
                ]
            return "unavailable", []
        except (TypeError, ValueError, AttributeError, KeyError, IndexError):
            return "invalid_response", []

    key = (
        get_settings().db_path,
        identifier("private", repr((owner, source, q, field, mode, offset, options, "stem-2"))),
    )

    async def load():
        hit = cache.get(key)
        if hit is not None:
            return *hit, "cached"
        items = await acquire(source, q, field, mode, offset, **options)
        fetched_at = datetime.now(UTC).isoformat()
        cache[key] = items, fetched_at
        return items, fetched_at, "live"

    try:
        items, fetched_at, state = await singleflight(key, load)
        if page_info is not None:
            page_info.update(fetched_at=fetched_at, cache_status=state)
        return ("success" if items else "empty"), [
            item.model_copy(deep=True) for item in items
        ]
    except (httpx.HTTPStatusError, HTTPException) as exc:
        status = (
            exc.status_code
            if isinstance(exc, HTTPException)
            else exc.response.status_code
        )
        return {
            402: "budget_exhausted",
            403: "restricted",
            404: "not_found",
            429: "rate_limited",
            422: "invalid_query",
            502: "invalid_response",
        }.get(status, "unavailable"), []
    except (TimeoutError, httpx.HTTPError):
        return "unavailable", []
    except (TypeError, ValueError, AttributeError, KeyError, IndexError):
        return "invalid_response", []

def catalog_paper(item):
    return catalog.CatalogPaper(
        id=item.version.external_id, title=item.title, authors=item.authors,
        abstract=item.abstract or "", published=item.published or "", updated=item.updated_date,
        categories=item.categories, primary_category=item.categories[0],
        abstract_url=item.version.source_link.url,
        html_url=item.version.html.url if item.version.html else "",
    )


async def catalog_page(owner, q, fields, sort, lower, upper, cursor, size, intro=False):
    """Metadata pages for Workspace and Sema. Keep legacy HTML clients unchanged."""
    from . import store
    from .schemas import CODES

    if set(fields) - CODES or (q and not re.search(r"\w", q)):
        raise HTTPException(422, "Invalid STEM search")
    signature = identifier("stem", repr((owner, q, fields, sort, lower, upper, size, intro, 1)))
    offset = catalog.decode_cursor(cursor, signature)["s"] if cursor else 0
    if offset % size or offset + size > 10000:
        raise HTTPException(422, "Invalid cursor")
    info = {}
    status, items = await search(
        "arxiv", q, owner, ",".join(fields), offset=offset,
        sort=sort, lower=lower, upper=upper, size=size, intro=intro, page_info=info,
    )
    if status not in ("success", "empty"):
        raise HTTPException({"rate_limited": 429, "invalid_query": 422}.get(status, 503), status)
    for item in items:
        previous = store.read(item.version.id)
        if previous and not item.version.html and previous.version.html:
            item.version.html = previous.version.html
        if not previous or previous != item.model_copy(update={"access": {}}):
            store.register(item)
    more = (not catalog.identifier_query(q) and len(items) == size
            and offset + 2 * size <= 10000)
    now = datetime.now(UTC)
    token = catalog.encode_cursor({
        "h": signature, "v": 1, "s": offset + size,
        "lo": str(lower or "1991-01-01"), "hi": str(upper or now.date()),
    }) if more else None
    return catalog.CatalogPage(
        papers=[catalog_paper(i) for i in items], scanned=len(items), next_cursor=token,
        has_more=more, total_candidates=None, **info,
    )
