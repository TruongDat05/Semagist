"""Live, paginated arXiv discovery. Only source-advertised HTML editions qualify.

Metadata comes from the scoped local index or Atom API. HTML availability comes from official
listing/abstract links. No synthetic papers or third-party discovery fallback.
The bounded SQLite cache survives restart and is separate from owner data.
"""

import asyncio
import base64
from dataclasses import dataclass
from datetime import date, datetime, timezone, timedelta
import hashlib
import json
import random
import re
import time
import unicodedata
import zlib
from typing import Awaitable, Callable, Literal
from urllib.parse import urljoin, urlsplit
from weakref import WeakKeyDictionary
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

from backend.app.core.db import get_connection, transaction
from backend.app.core.http import http_session, pooled_http, retain_session, release_session
from backend.app.retrieval import scholarly
from backend.app.retrieval.arxiv_gateway import gateway, canonical_key, unpack_document

ARXIV = "https://arxiv.org"
ATOM = "{http://www.w3.org/2005/Atom}"
AX = "{http://arxiv.org/schemas/atom}"
OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"
ID_PATTERN = r"(?:\d{4}\.\d{4,5}|[a-zA-Z][a-zA-Z.-]*/\d{7})(?:v[1-9]\d*)?"

# Names verified against https://arxiv.org/category_taxonomy, 2026-11-29.
_CATEGORY_NAMES = {
    "AI": "Artificial Intelligence", "AR": "Hardware Architecture",
    "CC": "Computational Complexity", "CE": "Computational Engineering, Finance, and Science",
    "CG": "Computational Geometry", "CL": "Computation and Language",
    "CR": "Cryptography and Security", "CV": "Computer Vision and Pattern Recognition",
    "CY": "Computers and Society", "DB": "Databases",
    "DC": "Distributed, Parallel, and Cluster Computing", "DL": "Digital Libraries",
    "DM": "Discrete Mathematics", "DS": "Data Structures and Algorithms",
    "ET": "Emerging Technologies", "FL": "Formal Languages and Automata Theory",
    "GL": "General Literature", "GR": "Graphics", "GT": "Computer Science and Game Theory",
    "HC": "Human-Computer Interaction", "IR": "Information Retrieval",
    "IT": "Information Theory", "LG": "Machine Learning", "LO": "Logic in Computer Science",
    "MA": "Multiagent Systems", "MM": "Multimedia", "MS": "Mathematical Software",
    "NA": "Numerical Analysis", "NE": "Neural and Evolutionary Computing",
    "NI": "Networking and Internet Architecture", "OH": "Other Computer Science",
    "OS": "Operating Systems", "PF": "Performance", "PL": "Programming Languages",
    "RO": "Robotics", "SC": "Symbolic Computation", "SD": "Sound",
    "SE": "Software Engineering", "SI": "Social and Information Networks",
    "SY": "Systems and Control",
}
_AI = {"AI", "CL", "CV", "IR", "LG", "MA", "NE", "RO"}
_SYSTEMS = {"AR", "CR", "DB", "DC", "NI", "OS", "PF", "PL", "SE"}
CATEGORIES = [
    {"id": "cs." + key, "name": value, "group":
     "AI & machine learning" if key in _AI else
     "Systems & software" if key in _SYSTEMS else "Computer science"}
    for key, value in _CATEGORY_NAMES.items()
] + [{"id": "stat.ML", "name": "Machine Learning (Statistics)", "group": "AI & machine learning"}]
CATEGORY_IDS = {item["id"] for item in CATEGORIES}


class CatalogPaper(BaseModel):
    id: str
    title: str
    authors: list[str]
    abstract: str
    published: str
    updated: str | None = None
    categories: list[str]
    primary_category: str
    html_url: str = ""
    abstract_url: str


class HtmlCheckSummary(BaseModel):
    verified_count: int = 0
    unavailable_count: int = 0
    failed_count: int = 0
    failed_ids: list[str] = Field(default_factory=list)


class CatalogPage(BaseModel):
    papers: list[CatalogPaper]
    next_cursor: str | None
    has_more: bool
    total_candidates: int | None
    scanned: int
    source: str = "arxiv.org"
    fetched_at: str
    cache_status: Literal["live", "cached", "stale"]
    warnings: list[str] = Field(default_factory=list)
    html_checks: HtmlCheckSummary = Field(default_factory=HtmlCheckSummary)


class RecheckResponse(BaseModel):
    papers: list[CatalogPaper] = Field(default_factory=list)
    unavailable_ids: list[str] = Field(default_factory=list)
    failed_ids: list[str] = Field(default_factory=list)
    checked_at: str


_ABS_META_RE = re.compile(r'<meta\b[^>]*\bname=["\']citation_arxiv_id["\']', re.I)
_HTML_ARTICLE_RE = re.compile(r'<[a-z0-9]+\b[^>]*\bclass=["\'][^"\']*\bltx_document\b', re.I)


def validate_id(paper_id: str) -> str:
    if not re.fullmatch(ID_PATTERN, paper_id):
        raise HTTPException(422, "Invalid arXiv identifier.")
    return paper_id


def matches_requested_id(actual: str, requested: str) -> bool:
    return re.sub(r'v\d+$','',actual)==re.sub(r'v\d+$','',requested) and (
        not re.search(r'v\d+$',requested) or actual==requested)


def official_html_link(href: str, paper_id: str) -> str | None:
    """Accept only arXiv's advertised link for the requested exact version."""
    link = urlsplit(urljoin(ARXIV, href))
    if link.scheme != "https" or link.netloc != "arxiv.org" or link.query:
        return None
    target = link.path.removeprefix("/html/")
    if not link.path.startswith("/html/") or not re.fullmatch(ID_PATTERN, target):
        return None
    if re.sub(r"v\d+$", "", target) != re.sub(r"v\d+$", "", paper_id):
        return None
    if re.search(r"v\d+$", paper_id) and target != paper_id:
        return None
    return f"{ARXIV}/html/{target}"


def parse_atom(body: str, *, metadata: bool = False) -> tuple[list[CatalogPaper], int]:
    try:
        root = ET.fromstring(body)
        if root.tag != ATOM + "feed":
            raise ValueError("Not an Atom feed")
        total = int(root.findtext(OPENSEARCH + "totalResults", "0"))
    except (ET.ParseError, ValueError) as exc:
        raise HTTPException(502, "arXiv returned an unreadable metadata feed. Please retry.") from exc
    papers = []
    for entry in root.findall(ATOM + "entry"):
        raw_id = (entry.findtext(ATOM + "id") or "").split("/abs/")[-1]
        if not re.fullmatch(ID_PATTERN, raw_id):
            if '/api/errors#' in raw_id and any(code in raw_id for code in ('incorrect_id', 'incorrect_query', 'invalid_query')):
                raise HTTPException(422, 'arXiv rejected this query or identifier. Check the search terms and filters.')
            raise HTTPException(502, "arXiv could not complete this search. Try a narrower query.")
        categories = [c.get("term", "") for c in entry.findall(ATOM + "category")]
        primary = entry.find(AX + "primary_category")
        # A non-CS cross-list is allowed only when a supported category is present.
        if not metadata and not CATEGORY_IDS.intersection(categories):
            continue
        title = " ".join((entry.findtext(ATOM + "title") or "").split())
        if metadata and (not title or not categories):
            raise ValueError("invalid_entry")
        if not title:
            continue
        papers.append(CatalogPaper(
            id=raw_id, title=title,
            authors=[a.findtext(ATOM + "name", "") for a in entry.findall(ATOM + "author")],
            abstract=" ".join((entry.findtext(ATOM + "summary") or "").split()),
            published=entry.findtext(ATOM + "published", ""),
            updated=entry.findtext(ATOM + "updated"), categories=categories,
            primary_category=primary.get("term", categories[0]) if primary is not None else categories[0],
            abstract_url=f"{ARXIV}/abs/{raw_id}",
            html_url=next((url for link in entry.findall(ATOM + "link")
                           if (url := official_html_link(link.get("href", ""), raw_id))), ""),
        ))
    return papers, total


def listing_links(body: str) -> dict[str, str | None]:
    """A present listing entry without an HTML link is a verified negative."""
    soup = BeautifulSoup(body, "html.parser")
    links: dict[str, str | None] = {}
    for item in soup.select("dt"):
        abstract = item.select_one('a[href*="/abs/"]')
        if not abstract:
            continue
        paper_id = str(abstract.get("href", "")).split("/abs/")[-1]
        if not re.fullmatch(ID_PATTERN, paper_id):
            continue
        links[paper_id] = next((url for a in item.select("a[href]")
                               if (url := official_html_link(str(a["href"]), paper_id))), None)
    return links


@dataclass
class Document:
    body: str
    fetched_at: float
    state: Literal["live", "cached", "stale"]


def _cache_read(key: str):
    conn = get_connection()
    conn.execute("CREATE TABLE IF NOT EXISTS arxiv_catalog_cache "
                 "(cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at REAL NOT NULL)")
    local = conn.execute("SELECT payload, fetched_at FROM arxiv_catalog_cache WHERE cache_key=?", (key,)).fetchone()
    if local and isinstance(local["payload"], bytes):
        body = unpack_document(local["payload"])
        return {"payload": body, "fetched_at": local["fetched_at"]} if body is not None else None
    shared = gateway().cached(key)
    if shared and (not local or shared['fetched_at'] > local['fetched_at']):
        return shared
    if local:
        gateway().store(key, local['payload'], local['fetched_at'])
    return local


def _cache_write(key: str, body: str, fetched_at: float | None = None) -> None:
    _cache_read(key)  # Initialise the separate cache on both read and write paths.
    gateway().store(key, body, fetched_at or time.time())
    from backend.app.retrieval.arxiv_gateway import _metadata_limits
    max_entries, max_bytes = _metadata_limits()
    payload = zlib.compress(body.encode(), level=3) if urlsplit(key).path.startswith("/html/") else body
    with transaction() as conn:
        conn.execute("INSERT OR REPLACE INTO arxiv_catalog_cache VALUES (?, ?, ?)", (key, payload, fetched_at or time.time()))
        conn.execute("DELETE FROM arxiv_catalog_cache WHERE cache_key IN "
                     "(SELECT cache_key FROM arxiv_catalog_cache ORDER BY fetched_at DESC LIMIT -1 OFFSET ?)",
                     (max_entries,))
        # ponytail: bounded local cache; use a shared cache/limiter before adding workers.
        while conn.execute("SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM arxiv_catalog_cache").fetchone()[0] > max_bytes:
            conn.execute("DELETE FROM arxiv_catalog_cache WHERE cache_key="
                         "(SELECT cache_key FROM arxiv_catalog_cache ORDER BY fetched_at LIMIT 1)")


_HTML_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()
_SOURCE_BACKOFF: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, float]] = WeakKeyDictionary()


def _html_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _HTML_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(8)
        _HTML_SEMAPHORES[loop] = sem
    return sem


async def _reserve_fetch_slot(lock: asyncio.Lock, last_attr: str, pace: float, key: str, ttl: int) -> Document | None:
    """Reserve a paced request slot inside lock, returning a fresh cached document if present."""
    async with lock:
        cached = _cache_read(key)
        if cached and time.time() - cached["fetched_at"] < ttl:
            return Document(cached["payload"], cached["fetched_at"], "cached")
        wait = max(0.0, pace - (time.monotonic() - getattr(scholarly, last_attr, 0.0)))
        if wait > 0:
            await asyncio.sleep(wait)
        setattr(scholarly, last_attr, time.monotonic())
        return None


def _check_document_rights(path: str) -> None:
    if path.startswith(("/html/", "/pdf/")):
        from backend.app import policy
        policy.require(path.split("/", 2)[2].removesuffix(".pdf"), "fetch", "cache")


async def _fetch_document(url: str, params: dict | None = None, ttl: int = 900) -> Document:
    """Bounded arXiv fetcher respecting API pacing while allowing concurrent HTML checks.

    Persist successful bounded bodies. A source failure can use a dated stale
    entry, never fixture content. No redirects to other hosts are followed.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in {"arxiv.org", "export.arxiv.org"}:
        raise ValueError("Only official arXiv endpoints may be fetched")
    key = str(httpx.URL(url, params=params))
    cached = _cache_read(key)
    if cached and time.time() - cached["fetched_at"] < ttl:
        gateway().count(key, 'cache_hit')
        return Document(cached["payload"], cached["fetched_at"], "cached")
    gateway().count(key, 'cache_miss')
    source = parts.netloc + ('/api' if parts.path == '/api/query' else '/search' if parts.path.startswith('/search/') else '')
    backoff = _SOURCE_BACKOFF.setdefault(asyncio.get_running_loop(), {})
    if backoff.get(source, 0) > time.monotonic():
        if cached and time.time() - cached['fetched_at'] < 7 * 86400:
            gateway().count(key, 'stale_served')
            return Document(cached['payload'], cached['fetched_at'], 'stale')
        raise HTTPException(503, 'arXiv is temporarily unavailable. Please retry in a moment.')
    try:
        is_api = parts.netloc == "export.arxiv.org" or parts.path == "/api/query"
        lock = scholarly._ARXIV_LOCK if is_api else scholarly._HTML_LOCK
        pace = 3.0 if is_api else 0.05
        last_attr = "_last_arxiv_request" if is_api else "_last_html_request"
        from backend.app.core.http import retry_delay

        async def _perform_get() -> tuple[str, float | None]:
            req_timeout = 12.0 if parts.path.startswith("/abs/") else 25.0 if parts.path.startswith("/html/") else 20.0
            async with gateway().slot(key):
                # A different worker/environment may have filled the public
                # metadata cache while this request waited in the host queue.
                _check_document_rights(parts.path)
                shared = gateway().cached(key)
                if shared and time.time() - shared['fetched_at'] < ttl:
                    gateway().count(key, 'deduplicated')
                    return shared['payload'], shared['fetched_at']
                try:
                    async with asyncio.timeout(req_timeout), http_session() as client:
                        async with client.stream(
                            "GET", key,
                            headers={"User-Agent": "Semagist/0.2 (arXiv research discovery)",
                                     "Accept": "application/atom+xml,text/html",
                                     "Accept-Encoding": "gzip, deflate"},
                        ) as response:
                            gateway().response(key, response.status_code, retry_delay(response, 0, maximum=86400))
                            response.raise_for_status()
                            body_bytes = bytearray()
                            async for chunk in response.aiter_bytes():
                                body_bytes.extend(chunk)
                                if len(body_bytes) > 8 * 1024 * 1024:
                                    raise ValueError("Source document exceeds 8 MiB")
                            return body_bytes.decode("utf-8", errors="replace"), None
                except (httpx.TimeoutException, httpx.TransportError, TimeoutError):
                    gateway().response(key, 'transport_error')
                    raise

        for attempt in range(3):
            try:
                if is_api:
                    async with lock:
                        cached = _cache_read(key)
                        if cached and time.time() - cached["fetched_at"] < ttl:
                            return Document(cached["payload"], cached["fetched_at"], "cached")
                        await asyncio.sleep(max(0, pace - (time.monotonic() - getattr(scholarly, last_attr, 0.0))))
                        setattr(scholarly, last_attr, time.monotonic())
                        body, shared_at = await _perform_get()
                else:
                    async with _html_semaphore():
                        hit = await _reserve_fetch_slot(lock, last_attr, pace, key, ttl)
                        if hit is not None:
                            return hit
                        body, shared_at = await _perform_get()
                break
            except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError, TimeoutError) as error:
                response = getattr(error, 'response', None)
                status = response.status_code if response is not None else None
                delay = retry_delay(response, attempt)
                if status in {403, 429}:
                    # Do not hammer an unavailable source once per query or
                    # per abstract. Fresh cached documents remain usable.
                    defer = retry_delay(response, attempt, maximum=86400)
                    backoff[source] = time.monotonic() + max(60 if status == 403 else 30, defer if defer is not None else 86400)
                    raise
                if (attempt == 2 or delay is None or
                        (status is not None and status not in {408, 429, 500, 502, 503, 504})):
                    raise
                # Release the shared limiter during backoff; cancellation remains
                # immediate and every retry must reacquire the normal pacing slot.
                await asyncio.sleep(delay + random.uniform(0.05, 0.25))
        if not body.strip():
            raise ValueError("Empty source response")
        # Do not cache access challenges or error pages as metadata/HTML negatives.
        if "<title>Just a moment" in body or "<title>Access Denied" in body:
            raise ValueError("Source challenge")
        if parts.path == "/api/query":
            parse_atom(body)
        elif parts.path.startswith('/search/'):
            search = BeautifulSoup(body, 'html.parser')
            heading = search.select_one('h1')
            heading = heading.get_text(' ', strip=True) if heading else ''
            if search.select_one('.notification.is-warning'):
                raise HTTPException(422, 'arXiv rejected the search parameters. Check the query and date range.')
            if not (re.search(r'Showing\s+\d', heading) or 'query returned no results' in heading.lower()):
                raise HTTPException(502, 'arXiv returned an unreadable search response. Please retry.')
        elif parts.path.startswith("/abs/"):
            if not _ABS_META_RE.search(body):
                raise ValueError("Invalid abstract page")
        elif parts.path.startswith("/html/"):
            if not _HTML_ARTICLE_RE.search(body):
                raise ValueError("No HTML article in source response")
        if shared_at is not None:
            return Document(body, shared_at, "cached")
        _check_document_rights(parts.path)
        _cache_write(key, body)
        return Document(body, time.time(), "live")
    except (httpx.HTTPError, ValueError, HTTPException, TimeoutError) as exc:
        if isinstance(exc, HTTPException) and exc.status_code == 403:
            raise
        if cached and time.time() - cached["fetched_at"] < 7 * 86400:
            gateway().count(key, 'stale_served')
            return Document(cached["payload"], cached["fetched_at"], "stale")
        if isinstance(exc, HTTPException):
            raise
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 400:
            raise HTTPException(422, "arXiv rejected this query. Check the search terms and filters.") from exc
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404:
            raise HTTPException(404, 'The requested arXiv source could not be found.') from exc
        if isinstance(exc, ValueError):
            raise HTTPException(502, "arXiv returned an unreadable source response. Please retry.") from exc
        import logging
        logging.getLogger(__name__).warning("arXiv fetch failed url=%s status=%s error=%s cache=%s", key,
            getattr(getattr(exc, 'response', None), 'status_code', None), type(exc).__name__, 'miss' if not cached else 'expired')
        raise HTTPException(503, "arXiv is temporarily unavailable. Please retry in a moment.") from exc


# Each shared operation is cancelled when its last consumer leaves. The source
# limiter remains authoritative even when several UI requests are in flight.
_INFLIGHT: dict[tuple, list] = {}


async def fetch_document(url: str, params: dict | None = None, ttl: int = 900) -> Document:
    if urlsplit(url).netloc not in {"arxiv.org","export.arxiv.org"}:
        raise ValueError("Only official arXiv endpoints may be fetched")
    path = urlsplit(url).path
    if path.startswith("/search"):
        raise HTTPException(503, "Website search is unavailable. Retry the API later.")
    _check_document_rights(path)
    if not (path == "/api/query" or path.startswith(("/abs/", "/list/", "/html/", "/pdf/"))):
        raise HTTPException(403, "unsupported_source")
    key = (asyncio.get_running_loop(), canonical_key(str(httpx.URL(url, params=params))), ttl)
    entry = _INFLIGHT.get(key)
    if entry is None:
        entry = [asyncio.create_task(_fetch_document(url, params, ttl)), 0, retain_session()]
        _INFLIGHT[key] = entry
    else:
        gateway().count(str(httpx.URL(url, params=params)), 'deduplicated')
    entry[1] += 1
    try:
        result = await asyncio.shield(entry[0])
        _check_document_rights(path)
        return result
    finally:
        entry[1] -= 1
        if not entry[1]:
            _INFLIGHT.pop(key, None)
            if not entry[0].done():
                entry[0].cancel()
            # Retrieve exceptions and await cleanup before closing an owned pool.
            await asyncio.gather(entry[0], return_exceptions=True)
            await release_session(entry[2])


def abstract_html_link(body: str, paper_id: str) -> str:
    soup = BeautifulSoup(body, "html.parser")
    identity = soup.select_one('meta[name="citation_arxiv_id"]')
    if identity is None or not matches_requested_id(str(identity.get("content", "")), re.sub(r"v\d+$", "", paper_id)):
        raise HTTPException(502, "arXiv returned an abstract for a different paper.")
    # arXiv citation_arxiv_id may omit the version; advertised links must still
    # match the requested exact version via official_html_link.
    return next((url for a in soup.select('a[href*="/html/"]')
                 if (url := official_html_link(str(a["href"]), paper_id))), "")


async def abstract_record(paper_id: str) -> tuple[CatalogPaper, Document]:
    """Read identity, first-submission date and version proof from official metadata."""
    validate_id(paper_id)
    doc = await fetch_document(ARXIV + '/abs/' + paper_id, ttl=86400)
    soup = BeautifulSoup(doc.body, 'html.parser')
    def meta(name):
        return [str(m.get('content', '')).strip() for m in soup.select(f'meta[name="{name}"]')]
    identity = meta('citation_arxiv_id')
    title, dates = meta('citation_title'), meta('citation_date')
    abstract = soup.select_one('blockquote.abstract')
    base = re.sub(r'v\d+$', '', paper_id)
    if not identity or re.sub(r'v\d+$','',identity[0]) != base or not title or not dates or abstract is None:
        raise HTTPException(502, 'arXiv returned incomplete or mismatched abstract metadata.')
    # Version-specific pages explicitly advertise that version's HTML URL. A
    # history list also includes later versions, so max(history) is not proof.
    versioned = paper_id
    history = soup.select_one('.submission-history')
    history_text = history.get_text(' ',strip=True) if history else ''
    if not re.search(r'v\d+$', paper_id):
        versions = re.findall(r'\[v(\d+)\]', history_text)
        if not versions:
            raise HTTPException(502, 'arXiv did not identify the source version.')
        versioned = base + 'v' + str(max(map(int, versions)))
    try:
        from email.utils import parsedate_to_datetime
        timestamps = {int(version): parsedate_to_datetime(value+' UTC').astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            for version,value in re.findall(r'\[v(\d+)\]\s*([^\[\]]+?\d{2}:\d{2}:\d{2})\s+UTC', history_text)}
        published = timestamps[1]
        updated = timestamps[int(re.search(r'v(\d+)$',versioned)[1])]
    except (ValueError, KeyError, TypeError) as error:
        raise HTTPException(502, 'arXiv returned an invalid submission date.') from error
    subjects = soup.select_one('.subjects')
    categories = re.findall(r'\(([A-Za-z-]+(?:\.[A-Za-z-]+)?)\)', subjects.get_text(' ',strip=True) if subjects else '')
    if not categories:
        raise HTTPException(502, 'arXiv did not identify the source categories.')
    paper = CatalogPaper(id=versioned, title=title[0], authors=meta('citation_author'),
        abstract=re.sub(r'^Abstract:\s*','',abstract.get_text(' ',strip=True)),published=published,updated=updated,
        categories=categories,primary_category=categories[0],abstract_url=ARXIV+'/abs/'+versioned,
        html_url=abstract_html_link(doc.body,versioned))
    return paper, doc


def matches_author_name(authors: list[str], query: str) -> bool:
    def words(value):
        value = ''.join(c for c in unicodedata.normalize('NFKD', value.casefold()) if not unicodedata.combining(c))
        return set(re.findall(r'\w+', value))
    requested = words(query)
    return bool(requested) and any(requested <= words(name) for name in authors)


def normalized_title(value: str) -> str:
    return ' '.join(re.findall(r'[\w]+(?:[-.][\w]+)*', value, re.UNICODE)).casefold()


_TITLE_INDEX_SEEDED: set[str] = set()


def cached_exact_titles(q: str, fields: list[str], lower: str, upper: str) -> list[tuple[CatalogPaper, float]]:
    title_key = normalized_title(q)
    if len(title_key.split()) < 2:
        return []
    store = gateway()
    identity = str(store.path)
    if identity not in _TITLE_INDEX_SEEDED:
        # Reuse only the existing server-verified public paper cache. This
        # bounded migration does not inspect personal libraries or DOM uploads.
        conn = get_connection()
        _cache_read('init')
        for row in conn.execute("SELECT payload,fetched_at FROM arxiv_catalog_cache WHERE cache_key LIKE 'paper:%' AND fetched_at>?", (time.time()-86400,)).fetchall():
            try:
                paper = CatalogPaper.model_validate_json(row['payload'])
                store.remember_paper(paper.model_dump(), normalized_title(paper.title), row['fetched_at'])
            except ValueError:
                continue
        _TITLE_INDEX_SEEDED.add(identity)
    result = []
    for row in store.exact_titles(title_key):
        paper = CatalogPaper.model_validate_json(row['payload'])
        if (official_html_link(paper.html_url, paper.id) and
                (not fields or set(fields).intersection(paper.categories)) and
                lower <= paper.published[:10] <= upper):
            result.append((paper, row['fetched_at']))
    return result


def relevance_rank(q: str, index: int, paper: CatalogPaper) -> tuple:
    normalized = normalized_title(q)
    tokens = set(normalized.split())
    title = normalized_title(paper.title)
    title_tokens = set(title.split())
    abstract_tokens = set(normalized_title(paper.abstract).split())
    return (0 if title == normalized else 1,
            0 if normalized and normalized in title else 1,
            0 if tokens and tokens <= title_tokens else 1,
            -len(tokens & (title_tokens | abstract_tokens)), index)


async def official_search_page(q, fields, sort, state, page_size, *, date_bounds=None, progress=None):
    """Official HTML search when Atom is unavailable. Pin its cursor namespace.

    The broad CS/statistics candidate set is filtered against verified abstract
    metadata below. Counts describe candidates, never a claimed exact match count.
    """
    params = {'advanced':'1','classification-computer_science':'y','classification-statistics':'y',
        'classification-include_cross_list':'include','date-filter_by':'date_range',
        'date-from_date':state['lo'],'date-to_date':state['hi'],'date-date_type':'submitted_date_first',
        'abstracts':'show','size':'50','order':{'newest':'-submitted_date','oldest':'submitted_date','relevance':''}[sort],
        'start':(state['s']//50)*50}
    text = ' '.join(re.findall(r'[\w]+(?:[-.][\w]+)*', q, re.UNICODE))
    if text:
        # arXiv's text analyzer drops stop words. Independent AND clauses for
        # words such as "is"/"all" can turn a valid full title into zero hits.
        params.update({'terms-0-operator': 'AND', 'terms-0-term': text, 'terms-0-field': 'all'})
    if not q.strip():
        scopes = fields if len(fields) == 1 else ['cs.*','stat.ML']
        for i, category in enumerate(scopes):
            params.update({f'terms-{i}-operator':'OR' if i else 'AND',f'terms-{i}-term':category,f'terms-{i}-field':'all'})
    documents = []
    async def search(lower, upper, offset=0, *, title=False, author=None):
        # arXiv HTML search uses an exclusive upper date (and rejects equal
        # bounds), unlike the inclusive Atom submittedDate range.
        exclusive_upper = str(date.fromisoformat(upper) + timedelta(days=1))
        request = {**params, 'date-from_date':lower, 'date-to_date':exclusive_upper, 'start':offset}
        if title:
            request.update({'terms-0-term': f'"{text}"', 'terms-0-field': 'title'})
        elif (author if author is not None else state.get('html_author', False)):
            request.update({'terms-0-term': text, 'terms-0-field': 'author'})
        doc = await fetch_document(ARXIV+'/search/advanced',request)
        documents.append(doc)
        soup = BeautifulSoup(doc.body, 'html.parser')
        title = soup.select_one('h1')
        heading = title.get_text(' ',strip=True) if title else ''
        match = re.search(r'of ([\d,]+) results?',heading)
        if match:
            return soup,int(match[1].replace(',',''))
        if 'query returned no results' in heading.lower():
            return soup,0
        raise HTTPException(502,'arXiv returned an unreadable HTML search response.')
    author_soup = None
    author_total = 0
    if 'html_author' not in state and not state['s'] and 2 <= len(text.split()) <= 3:
        author_soup,author_total = await search(state['lo'],state['hi'],author=True)
        names = [name.get_text(' ',strip=True) for entry in author_soup.select('li.arxiv-result .authors')
                 for name in (entry.select('a') or [entry])]
        state['html_author'] = bool(author_total and matches_author_name(names,text))
    author_mode = state.get('html_author', False)
    # HTML's submitted_date order is the latest version, while the product's
    # date range and order refer to original submissions. Search original-date
    # buckets, never silently substitute latest-version ordering.
    if sort != 'relevance':
        if not state.get('html_day'):
            bound_lo,bound_hi = date.fromisoformat(state['lo']),date.fromisoformat(state['hi'])
            # Most first-page requests concern the last few days. Start there,
            # expanding only when empty, rather than bisecting 35 years first.
            span = 7
            recent_day = None
            if sort == 'newest':
                for offset in (0, 1):
                    day = bound_hi-timedelta(days=offset)
                    if day < bound_lo:
                        break
                    _,count = await search(str(day),str(day))
                    if count:
                        recent_day = day
                        break
            while recent_day is None:
                lower = max(bound_lo, bound_hi-timedelta(days=span-1)) if sort == 'newest' else bound_lo
                upper = bound_hi if sort == 'newest' else min(bound_hi, bound_lo+timedelta(days=span-1))
                _,count = await search(str(lower),str(upper))
                if count:
                    break
                if lower == bound_lo and upper == bound_hi:
                    return [],0,0,documents
                span *= 4
            if recent_day is not None:
                lower = upper = recent_day
            while lower < upper:
                middle = lower + (upper-lower)//2
                if sort == 'newest':
                    _,count = await search(str(middle+timedelta(days=1)),str(upper))
                    if count: lower = middle+timedelta(days=1)
                    else: upper = middle
                else:
                    _,count = await search(str(lower),str(middle))
                    if count: upper = middle
                    else: lower = middle+timedelta(days=1)
            state['html_day'] = str(lower)
            state['s'] = 0
        lo = hi = state['html_day']
    else:
        lo,hi = state['lo'],state['hi']
    allowed_lo,allowed_hi = date_bounds or (state['lo'],state['hi'])
    if sort != 'relevance':
        # HTML sorts by the latest revision, whereas this UI sorts original
        # submissions. A verified revision-time bound can prove the requested
        # newest prefix without downloading every abstract in a busy day.
        binding = hashlib.sha256(json.dumps(['chronological-v2',q,fields,sort,author_mode,lo,hi,allowed_lo,allowed_hi]).encode()).hexdigest()
        pointer_key = 'arxiv-day-current:'+binding
        pinned = state.get('html_bucket')
        pointer = _cache_read(pointer_key) if not pinned else None
        if pointer and time.time()-pointer['fetched_at'] < 900:
            pinned = json.loads(pointer['payload'])['bucket']
        cached = _cache_read(pinned) if pinned else None
        if state.get('html_bucket') and (not cached or time.time()-cached['fetched_at'] >= 7*86400):
            raise HTTPException(410,'This arXiv results snapshot expired. Refresh the search from the first page.')
        consumed_prefix = []
        expected_count = None
        complete = True
        if cached:
            payload = json.loads(cached['payload'])
            if payload.get('binding') != binding:
                raise HTTPException(422,'This arXiv cursor belongs to a different search.')
            ordered = [CatalogPaper.model_validate(p) for p in payload['papers']]
            documents.append(Document('',payload['source_fetched_at'],'stale' if payload['stale'] else 'cached'))
            complete = payload.get('complete', True)
            if not complete and payload.get('stable_count', 0) < state['s']+page_size:
                consumed_prefix = [p.id for p in sorted(ordered,key=lambda p:(p.published,p.id),reverse=sort=='newest')[:state['s']]]
                expected_count = payload['source_total']
                cached = None
        if not cached:
            soup,count = await search(lo,hi)
            if expected_count is not None and count != expected_count:
                raise HTTPException(503,'arXiv results changed while checking this day. Retry the search.')
            verified = {}
            source_ids = set()
            stable_count = 0
            complete = True
            for offset in range(0,count,50):
                if offset:
                    soup,new_count = await search(lo,hi,offset)
                    if new_count != count:
                        raise HTTPException(503,'arXiv results changed while checking this day. Retry the search.')
                search_fetched_at = documents[-1].fetched_at
                entries = soup.select('li.arxiv-result')
                if not entries:
                    raise HTTPException(502,'arXiv HTML pagination returned no advertised candidates.')
                batch_ids: list[str] = []
                for entry in entries:
                    link = entry.select_one('.list-title a[href]')
                    parts = urlsplit(str(link.get('href',''))) if link else None
                    if not parts or parts.scheme!='https' or parts.netloc!='arxiv.org' or not parts.path.startswith('/abs/'):
                        raise HTTPException(502,'arXiv search returned an invalid source link.')
                    identifier = validate_id(parts.path.removeprefix('/abs/'))
                    source_ids.add(re.sub(r'v\d+$','',identifier))
                    batch_ids.append(identifier)
                tasks = [asyncio.create_task(abstract_record(identifier)) for identifier in batch_ids]
                boundary = None
                try:
                    for task in asyncio.as_completed(tasks):
                        paper, source = await task
                        documents.append(source)
                        if re.sub(r'v\d+$','',paper.id) == re.sub(r'v\d+$','',batch_ids[-1]):
                            boundary = (paper, source)
                        if (CATEGORY_IDS.intersection(paper.categories) and (not fields or set(fields).intersection(paper.categories))
                                and (not author_mode or matches_author_name(paper.authors,text))
                                and allowed_lo <= paper.published[:10] <= allowed_hi):
                            verified[paper.id] = paper
                            if progress and paper.html_url:
                                ordered_so_far = sorted(verified.values(), key=lambda p:(p.published,p.id), reverse=sort=='newest')
                                visible = [p for p in ordered_so_far[state['s']:state['s']+page_size] if p.html_url]
                                await progress({'type':'snapshot', 'papers':[p.model_dump() for p in visible],
                                    'cache_status':'stale' if any(d.state=='stale' for d in documents) else 'live' if any(d.state=='live' for d in documents) else 'cached',
                                    'fetched_at':datetime.fromtimestamp(min(d.fetched_at for d in documents),timezone.utc).isoformat()})
                finally:
                    for task in tasks:
                        if not task.done(): task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                if progress:
                    await progress({'type':'progress','phase':'metadata','checked':min(offset+len(entries),count),
                        'total':count,'message':f'Checking original submission order: {min(offset+len(entries),count)} of {count} source records'})
                if sort == 'newest' and boundary is not None:
                    last_paper,last_doc = boundary
                    if last_doc.fetched_at < search_fetched_at and last_doc.state != 'stale':
                        # A cached old version could underestimate the bound.
                        # Refresh just this boundary record before trusting it.
                        await fetch_document(ARXIV+'/abs/'+batch_ids[-1],ttl=0)
                        last_paper,last_doc = await abstract_record(batch_ids[-1])
                        documents.append(last_doc)
                    if last_doc.state != 'stale' and last_doc.fetched_at >= search_fetched_at and last_paper.updated:
                        # Every unseen original submission is no later than
                        # its revision, which is no later than this boundary.
                        # Strict > keeps equal-timestamp/id ties correct.
                        stable_count = sum(p.published > last_paper.updated for p in verified.values())
                        if stable_count >= state['s']+page_size:
                            complete = offset+len(entries) >= count
                            break
            if complete and len(source_ids) != count:
                raise HTTPException(503,'arXiv pagination changed while checking source records. Retry the search.')
            ordered = sorted(verified.values(),key=lambda p:(p.published,p.id))
            if consumed_prefix and [p.id for p in sorted(ordered,key=lambda p:(p.published,p.id),reverse=sort=='newest')[:state['s']]] != consumed_prefix:
                raise HTTPException(503,'arXiv results changed while checking this day. Retry the search.')
            payload = {'binding':binding,'papers':[p.model_dump() for p in ordered],
                'complete':complete,'stable_count':stable_count,'source_total':count,
                'source_fetched_at':min(d.fetched_at for d in documents),'stale':any(d.state=='stale' for d in documents)}
            serialized = json.dumps(payload)
            pinned = 'arxiv-day:'+hashlib.sha256(serialized.encode()).hexdigest()
            _cache_write(pinned,serialized)
            _cache_write(pointer_key,json.dumps({'bucket':pinned}))
        state['html_bucket'] = pinned
        if sort == 'newest': ordered.reverse()
        total = len(ordered) if complete else payload['source_total']
        state['html_day_total'] = total
        selected = ordered[state['s']:state['s']+page_size]
        return selected,total,len(selected),documents
    title_mode = state.get('html_title', False)
    soup = author_soup if author_mode and author_soup is not None else None
    if soup is not None:
        total = author_total
    if not state['s'] and len(text.split()) >= 3 and not title_mode and not author_mode:
        title_soup,title_total = await search(lo,hi,title=True)
        if any(normalized_title(entry.get_text(' ',strip=True)) == text.casefold()
               for entry in title_soup.select('li.arxiv-result .title')):
            soup,total = title_soup,title_total
            title_mode = state['html_title'] = True
    if soup is None:
        soup,total = await search(lo,hi,(state['s']//50)*50,title=title_mode,author=author_mode)
    state['html_day_total'] = total
    links = []
    entries = soup.select('li.arxiv-result')
    if title_mode:
        entries.sort(key=lambda entry: normalized_title(entry.select_one('.title').get_text(' ',strip=True)) != text.casefold()
                     if entry.select_one('.title') else True)
    for entry in entries:
        link = entry.select_one('.list-title a[href]')
        parts = urlsplit(str(link.get('href',''))) if link else None
        if not parts or parts.scheme!='https' or parts.netloc!='arxiv.org' or not parts.path.startswith('/abs/'):
            raise HTTPException(502,'arXiv search returned an invalid source link.')
        links.append(validate_id(parts.path.removeprefix('/abs/')))
    offset = state['s']%50
    selected = links[offset:offset+page_size]
    if total > state['s'] and not selected:
        raise HTTPException(502,'arXiv HTML pagination returned no advertised candidates.')
    papers = []
    if selected:
        verified = {}
        finished = set()
        async def read_candidate(index, identifier):
            paper, source = await abstract_record(identifier)
            return index,paper,source
        tasks = [asyncio.create_task(read_candidate(index, identifier)) for index,identifier in enumerate(selected)]
        try:
            for task in asyncio.as_completed(tasks):
                index,paper,source = await task
                documents.append(source)
                finished.add(index)
                if (CATEGORY_IDS.intersection(paper.categories) and
                        (not fields or set(fields).intersection(paper.categories)) and
                        (not author_mode or matches_author_name(paper.authors,text)) and
                        allowed_lo <= paper.published[:10] <= allowed_hi):
                    verified[index] = paper
                    if paper.html_url:
                        _cache_write('paper:'+paper.id,paper.model_dump_json(),source.fetched_at)
                # Preserve the exact-title-first ordering while showing source-
                # verified results before slower unrelated abstracts finish.
                if progress and 0 in finished:
                    visible = [verified[i].model_dump() for i in sorted(verified) if verified[i].html_url]
                    if visible:
                        await progress({'type':'snapshot','papers':visible,
                            'cache_status':'stale' if any(d.state=='stale' for d in documents) else 'live' if any(d.state=='live' for d in documents) else 'cached',
                            'fetched_at':datetime.fromtimestamp(min(d.fetched_at for d in documents),timezone.utc).isoformat()})
                if progress:
                    await progress({'type':'progress','phase':'verification','checked':len(finished),'total':len(selected)})
        finally:
            for task in tasks:
                if not task.done(): task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
        papers = [verified[i] for i in sorted(verified)]
    return papers,total,len(selected),documents


def search_query(q: str, fields: list[str], lower: str, upper: str) -> str:
    scope = " OR ".join("cat:" + category for category in fields) if fields else "cat:cs.* OR cat:stat.ML"
    parts = [f"({scope})", f"submittedDate:[{lower.replace('-', '')}0000 TO {upper.replace('-', '')}2359]"]
    # Treat input as search text, not arbitrary API query syntax.
    words = re.findall(r"[\w]+(?:[-.][\w]+)*", q, re.UNICODE)
    if len(words) > 1:
        text = ' '.join(words)
        terms = ' AND '.join(f'all:"{word}"' for word in words)
        parts.append(f'(ti:"{text}" OR au:"{text}" OR ({terms}))')
    else:
        parts.extend(f'all:"{word}"' for word in words)
    return " AND ".join(parts)


def identifier_query(q: str) -> str | None:
    value = re.sub(r"^arxiv:\s*", "", q.strip(), flags=re.I)
    if value.startswith("https://"):
        link = urlsplit(value)
        if link.netloc not in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
            return None
        if not link.path.startswith(("/abs/", "/html/", "/pdf/")):
            return None
        value = link.path.split("/", 2)[-1].removesuffix(".pdf")
    return value if re.fullmatch(ID_PATTERN, value) else None


def encode_cursor(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_cursor(cursor: str, signature: str) -> dict:
    try:
        obj = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if obj.get("h") != signature or obj.get("v") != 1:
            raise ValueError("Different query")
        if type(obj.get("s")) is not int or not 0 <= obj["s"] < 30000:
            raise ValueError("Invalid offset")
        date.fromisoformat(obj["lo"]); date.fromisoformat(obj["hi"])
        if type(obj.get("day_seen", 0)) is not int or not 0 <= obj.get("day_seen", 0) < 30000:
            raise ValueError("Invalid day offset")
        if obj.get("day"):
            date.fromisoformat(obj["day"])
        if obj.get('html_day'):
            date.fromisoformat(obj['html_day'])
        for key in ['html_utc_lo','html_utc_hi']:
            if obj.get(key): date.fromisoformat(obj[key])
        if obj.get('html_bucket') and not re.fullmatch(r'arxiv-day:[0-9a-f]{64}',obj['html_bucket']):
            raise ValueError('Invalid source snapshot')
        return obj
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError) as exc:
        raise HTTPException(422, "This page cursor is invalid for the current search. Start from the first page.") from exc


async def _discover_uncached(q: str, fields: list[str], sort: str, date_from: date | None,
                   date_to: date | None, cursor: str | None, page_size: int,
                   progress: Callable[[dict], Awaitable[None]] | None = None) -> CatalogPage:
    signature = hashlib.sha256(json.dumps([q, fields, sort, str(date_from), str(date_to)]).encode()).hexdigest()[:24]
    state = decode_cursor(cursor, signature) if cursor else {
        "v": 1, "h": signature, "s": 0,
        "lo": str(date_from or date(1991, 1, 1)), "hi": str(date_to or datetime.now(timezone.utc).date()),
    }
    query = search_query(q, fields, state["lo"], state["hi"])
    documents = []
    async def emit(event: dict):
        if progress is not None:
            await progress(event)
    await emit({"type": "progress", "phase": "metadata", "message": "Searching arXiv metadata"})
    direct_id = identifier_query(q)
    fetch_size = min(max(page_size * 2, 24), 30) if (q.strip() and sort == "relevance" and not direct_id) else page_size
    params = {
        "search_query": query, "start": state["s"], "max_results": fetch_size,
        "sortBy": "relevance" if sort == "relevance" else "submittedDate",
        "sortOrder": "ascending" if sort == "oldest" else "descending",
    }
    if direct_id:
        params = {"id_list": direct_id}
    warnings = []
    batch = None
    enriched_exact = False
    batch_key = state.get('candidate_batch')
    if batch_key:
        if not isinstance(batch_key, str) or not re.fullmatch(r'catalog-candidates:[0-9a-f]{64}', batch_key):
            raise HTTPException(422, 'Invalid candidate snapshot cursor.')
        saved = _cache_read(batch_key)
        if not saved or time.time() - saved['fetched_at'] > 7 * 86400:
            raise HTTPException(410, 'This arXiv results snapshot expired. Refresh the search.')
        batch = json.loads(saved['payload'])
        if batch.get('signature') != signature or type(state.get('candidate_offset')) is not int or not 0 <= state['candidate_offset'] <= len(batch['papers']):
            raise HTTPException(422, 'This candidate snapshot belongs to a different search.')
        candidates = [CatalogPaper.model_validate(paper) for paper in batch['papers']]
        total, scanned = batch['total'], batch['scanned']
        enriched_exact = batch.get('enriched_exact', False)
        documents = [Document('', batch['source_fetched_at'], 'stale' if batch['stale'] else 'cached')]
    else:
        if state.get("transport") == "html":
            raise HTTPException(410, "This search cursor expired. Refresh the search.")
        from backend.app.research_metadata import sources
        info = {}
        local = await sources.local_arxiv_search(
            q, fields or sorted(CATEGORY_IDS), offset=state["s"], size=fetch_size,
            sort=sort, lower=date.fromisoformat(state["lo"]), upper=date.fromisoformat(state["hi"]),
            page_info=info,
        )
        if local is not None:
            candidates = [sources.catalog_paper(item) for item in local]
            scanned = len(candidates)
            total = state["s"] + scanned + int(scanned == fetch_size and not direct_id)
            state["transport"] = "local"
            documents.append(Document("", datetime.fromisoformat(info["fetched_at"]).timestamp(), "cached"))
        else:
            if state.get("transport") == "local":
                raise HTTPException(410, "Local search expired. Refresh the search.")
            try:
                doc = await fetch_document("https://export.arxiv.org/api/query", params, ttl=gateway().policy().metadata_ttl_seconds)
                documents.append(doc)
                candidates, total = parse_atom(doc.body)
                scanned = len(ET.fromstring(doc.body).findall(ATOM + "entry"))
            except HTTPException as error:
                if error.status_code != 503 or not direct_id:
                    raise
                candidate, doc = await abstract_record(direct_id)
                candidates, total, scanned = [candidate], 1, 1
                documents.append(doc)
                warnings.append("The arXiv Atom API is unavailable. Using verified abstract metadata.")
    if state.get("transport") == "local" and fields:
        from backend.app.research_metadata.scope import equivalent_codes
        fields = sorted(equivalent_codes(fields))
    # Defensive deduplication preserves the API order and pagination offset.
    candidates = list({paper.id: paper for paper in reversed(candidates)}.values())[::-1]
    await emit({"type": "progress", "phase": "verification", "checked": 0,
                "total": len(candidates), "message": "Checking source-advertised HTML editions"})
    if direct_id:
        if any(not matches_requested_id(paper.id,direct_id) for paper in candidates):
            raise HTTPException(502,"arXiv returned metadata for a different paper version.")
        candidates = [paper for paper in candidates if
                      (not fields or set(fields).intersection(paper.categories)) and
                      state["lo"] <= paper.published[:10] <= state["hi"]]
        total = len(candidates)
    else:
        # Keep filters authoritative even if an upstream result is cross-listed
        # incorrectly or its index has moved during this request.
        lower = str(date_from or date(1991,1,1))
        upper = str(date_to or datetime.now(timezone.utc).date())
        candidates = [paper for paper in candidates if
                      (not fields or set(fields).intersection(paper.categories)) and
                      lower <= paper.published[:10] <= upper]
        if state.get('transport') != 'html' and 2 <= len(q.split()) <= 3:
            norm_q = normalized_title(q)
            has_title_match = bool(norm_q) and any(norm_q in normalized_title(paper.title) for paper in candidates)
            if not has_title_match and any(matches_author_name(paper.authors, q) for paper in candidates):
                state['atom_author'] = True
            if state.get('atom_author'):
                candidates = [paper for paper in candidates if matches_author_name(paper.authors,q)]
    if q.strip() and sort == 'relevance' and not direct_id and batch is None and state.get('transport') != 'local':
        lower, upper = str(date_from or date(1991,1,1)), str(date_to or datetime.now(timezone.utc).date())
        exact = cached_exact_titles(q, fields, lower, upper)
        if not exact and len(normalized_title(q).split()) >= 4 and not any(normalized_title(p.title) == normalized_title(q) for p in candidates):
            title_query = search_query('', fields, lower, upper) + ' AND ti:"' + ' '.join(re.findall(r'[\w]+(?:[-.][\w]+)*', q, re.UNICODE)) + '"'
            try:
                title_doc = await asyncio.wait_for(fetch_document('https://export.arxiv.org/api/query', {
                    'search_query':title_query, 'start':0, 'max_results':30, 'sortBy':'relevance', 'sortOrder':'descending',
                }, ttl=gateway().policy().metadata_ttl_seconds), 4)
                title_papers, _ = parse_atom(title_doc.body)
                exact = [(p, title_doc.fetched_at) for p in title_papers if normalized_title(p.title) == normalized_title(q) and
                         (not fields or set(fields).intersection(p.categories)) and lower <= p.published[:10] <= upper]
            except (HTTPException, TimeoutError):
                pass  # A bounded title lookup must not discard broader verified results.
        ids = {paper.id for paper in candidates}
        added = [(paper, stamp) for paper, stamp in exact if paper.id not in ids]
        if added:
            enriched_exact = True
            candidates = [paper for paper, _ in added] + candidates
            documents.extend(Document('', stamp, 'cached') for _, stamp in added)
    if q.strip() and sort == 'relevance' and not direct_id and state.get('transport') != 'html':
        if batch is None and len(candidates) > page_size:
            candidates = [paper for index, paper in sorted(enumerate(candidates), key=lambda item: relevance_rank(q, *item))]
            batch = {
                'signature': signature, 'papers': [paper.model_dump() for paper in candidates],
                'total': total, 'scanned': scanned, 'enriched_exact': enriched_exact,
                'source_fetched_at': min(doc.fetched_at for doc in documents),
                'stale': any(doc.state == 'stale' for doc in documents),
            }
            payload = json.dumps(batch, separators=(',', ':'))
            batch_key = 'catalog-candidates:' + hashlib.sha256(payload.encode()).hexdigest()
            _cache_write(batch_key, payload)
            state['candidate_batch'], state['candidate_offset'] = batch_key, 0
        if batch is not None:
            offset = state['candidate_offset']
            candidates = candidates[offset:offset + page_size]
            scanned = len(candidates)
    # Reuse version-bound HTML proofs and verified non-HTML markers from local and shared caches.
    known_no_html: set[str] = set()
    for paper in candidates:
        cached = _cache_read("paper:" + paper.id)
        if not paper.html_url and cached and time.time() - cached["fetched_at"] < 86400:
            known = CatalogPaper.model_validate_json(cached["payload"])
            paper.html_url = official_html_link(known.html_url, paper.id) or ""
            if paper.html_url:
                documents.append(Document("", cached["fetched_at"], "cached"))
        if not paper.html_url:
            shared_paper = gateway().verified_paper(paper.id, max_age=86400)
            if shared_paper:
                known = CatalogPaper.model_validate_json(shared_paper["payload"])
                paper.html_url = official_html_link(known.html_url, paper.id) or ""
                if paper.html_url:
                    documents.append(Document("", shared_paper["fetched_at"], "cached"))
        if not paper.html_url:
            neg = _cache_read("nohtml:" + paper.id)
            if (neg and time.time() - neg["fetched_at"] < 21600) or gateway().is_unavailable(paper.id, ttl=21600):
                known_no_html.add(paper.id)
    # Count raw entries even when the defensive category check discarded one.
    recent_links: dict[str, str | None] = {}
    if (
        any(not p.html_url and p.id not in known_no_html for p in candidates)
        and not direct_id
        and sort == "newest"
        and state["s"] < 200
    ):
        try:
            archive = fields[0] if len(fields) == 1 else "cs"
            listing = await fetch_document(ARXIV + f"/list/{archive}/recent", {"show": 100}, ttl=300)
            recent_links = listing_links(listing.body)
            documents.append(listing)
        except HTTPException:
            pass  # Availability can still be established from each abstract page.

    checked = 0
    verified_count = 0
    unavailable_count = 0
    failed_ids: list[str] = []
    pending_checks: list[tuple[int, CatalogPaper]] = []

    async def _emit_verified_paper(paper: CatalogPaper) -> None:
        nonlocal verified_count
        verified_count += 1
        _cache_write("paper:" + paper.id, paper.model_dump_json(), min(d.fetched_at for d in documents))
        gateway().remember_paper(paper.model_dump(), normalized_title(paper.title), min(d.fetched_at for d in documents))
        await emit({
            "type": "paper",
            "paper": paper.model_dump(),
            "cache_status": (
                "stale" if any(d.state == "stale" for d in documents) else
                "live" if any(d.state == "live" for d in documents) else "cached"
            ),
            "fetched_at": datetime.fromtimestamp(min(d.fetched_at for d in documents), timezone.utc).isoformat(),
        })

    for idx, paper in enumerate(candidates):
        base_id = re.sub(r"v\d+$", "", paper.id)
        if not paper.html_url and base_id in recent_links:
            proposed = recent_links[base_id]
            paper.html_url = official_html_link(proposed, paper.id) or "" if proposed else ""
        if paper.html_url:
            checked += 1
            await _emit_verified_paper(paper)
            await emit({
                "type": "progress",
                "phase": "verification",
                "checked": checked,
                "total": len(candidates),
                "verified": verified_count,
                "unavailable": unavailable_count,
                "failed": len(failed_ids),
                "message": f"Checked {checked} of {len(candidates)} candidates; {verified_count} HTML editions verified",
            })
        elif paper.id in known_no_html and base_id not in recent_links:
            checked += 1
            unavailable_count += 1
            await emit({
                "type": "progress",
                "phase": "verification",
                "checked": checked,
                "total": len(candidates),
                "verified": verified_count,
                "unavailable": unavailable_count,
                "failed": len(failed_ids),
                "message": f"Checked {checked} of {len(candidates)} candidates; {verified_count} HTML editions verified",
            })
        else:
            pending_checks.append((idx, paper))

    if pending_checks:
        check_sem = asyncio.Semaphore(max(1, int(gateway().policy().html_concurrency)))

        async def _verify_candidate(paper: CatalogPaper) -> tuple[CatalogPaper, Document | None, Literal["ok", "unavailable", "failed"]]:
            # Bound concurrent abstract checks cleanly; distinguish 404/no-link from temporary errors.
            async with check_sem:
                try:
                    abstract_doc = await fetch_document(paper.abstract_url, ttl=86400)
                except HTTPException as exc:
                    if exc.status_code == 404:
                        return paper, None, "unavailable"
                    return paper, None, "failed"
                except TimeoutError:
                    return paper, None, "failed"
                try:
                    paper.html_url = abstract_html_link(abstract_doc.body, paper.id)
                except HTTPException:
                    return paper, abstract_doc, "failed"
                return paper, abstract_doc, ("ok" if paper.html_url else "unavailable")

        task_to_paper = {asyncio.create_task(_verify_candidate(paper)): paper for _, paper in pending_checks}
        pending_tasks = set(task_to_paper.keys())
        # Leave margin inside search_timeout_seconds so slow stragglers never discard verified results.
        check_deadline = time.monotonic() + max(6.0, float(gateway().policy().search_timeout_seconds) - 3.5)
        try:
            while pending_tasks:
                remaining = check_deadline - time.monotonic()
                if remaining <= 0:
                    break
                done, pending_tasks = await asyncio.wait(
                    pending_tasks,
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    break
                for done_task in done:
                    paper, abstract_doc, outcome = await done_task
                    checked += 1
                    if abstract_doc is not None:
                        documents.append(abstract_doc)
                    if outcome == "ok" and paper.html_url:
                        await _emit_verified_paper(paper)
                    elif outcome == "unavailable":
                        unavailable_count += 1
                        _cache_write("nohtml:" + paper.id, "1")
                        gateway().remember_unavailable(paper.id)
                    else:
                        failed_ids.append(paper.id)
                        _cache_write("cand:" + paper.id, paper.model_dump_json())
                    await emit({
                        "type": "progress",
                        "phase": "verification",
                        "checked": checked,
                        "total": len(candidates),
                        "verified": verified_count,
                        "unavailable": unavailable_count,
                        "failed": len(failed_ids),
                        "message": f"Checked {checked} of {len(candidates)} candidates; {verified_count} HTML editions verified",
                    })
            if pending_tasks:
                for task in pending_tasks:
                    paper = task_to_paper[task]
                    failed_ids.append(paper.id)
                    _cache_write("cand:" + paper.id, paper.model_dump_json())
                    task.cancel()
                await asyncio.gather(*pending_tasks, return_exceptions=True)
        finally:
            for task in task_to_paper:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*task_to_paper.keys(), return_exceptions=True)

    if failed_ids:
        failed_ids = list(dict.fromkeys(failed_ids))
        warnings.append("Some HTML editions could not be checked. Retry this search when arXiv recovers.")

    papers = [paper for paper in candidates if paper.html_url]
    if q.strip() and sort == "relevance" and not direct_id and len(papers) > 1:
        papers = [paper for index, paper in sorted(enumerate(papers), key=lambda item: relevance_rank(q, *item))]
    end = state["s"] + scanned
    has_more = scanned > 0 and end < total
    state["s"] = end
    # The legacy API caps each query at 30,000. For chronological browsing,
    # continue inside the last day with its exact consumed count, preserving
    # same-day entries instead of silently losing older/newer history.
    if candidates:
        last_day = candidates[-1].published[:10]
        in_day = sum(p.published[:10] == last_day for p in candidates)
        state["day_seen"] = in_day + (state.get("day_seen", 0) if state.get("day") == last_day else 0)
        state["day"] = last_day
    if has_more and end + page_size > 30000:
        if sort == "relevance":
            has_more = False
            warnings.append("arXiv limits relevance searches to 30,000 candidates. Narrow the date range or use a date sort to continue.")
        elif state.get("day"):
            state["hi" if sort == "newest" else "lo"] = state["day"]
            state["s"] = state["day_seen"]
    if state.get('transport') == 'html' and sort != 'relevance':
        day = state.get('html_day')
        if day and end >= state.get('html_day_total', 0):
            if sort == 'newest':
                state['hi'] = str(date.fromisoformat(day)-timedelta(days=1))
            else:
                state['lo'] = str(date.fromisoformat(day)+timedelta(days=1))
            state.pop('html_day', None)
            state.pop('html_bucket', None)
            state['s'] = 0
        has_more = bool(day) and state['lo'] <= state['hi']
        # Candidate counts in this adapter are per original-submission day.
        total = None
    if batch is not None:
        # state.s was incremented above; restore its upstream position while
        # consuming this pinned batch. Advance by the raw upstream span once.
        upstream_start = end - scanned
        consumed = state['candidate_offset'] + len(candidates)
        if consumed < len(batch['papers']):
            state['s'] = upstream_start
            state['candidate_offset'] = consumed
            has_more = True
        else:
            state['s'] = upstream_start + batch['scanned']
            state.pop('candidate_batch', None)
            state.pop('candidate_offset', None)
            has_more = state['s'] < total and state['s'] < 30000
    stale = any(d.state == "stale" for d in documents)
    if stale:
        warnings.append("arXiv is unavailable; showing previously fetched source data. HTML links may have changed.")
    return CatalogPage(
        papers=papers, next_cursor=encode_cursor(state) if has_more else None,
        has_more=has_more, total_candidates=None if enriched_exact or state.get("transport") == "local" else total, scanned=scanned,
        fetched_at=datetime.fromtimestamp(min(d.fetched_at for d in documents), timezone.utc).isoformat(),
        cache_status="stale" if stale else "live" if any(d.state == "live" for d in documents) else "cached",
        warnings=list(dict.fromkeys(warnings)),
        html_checks=HtmlCheckSummary(
            verified_count=len(papers),
            unavailable_count=unavailable_count,
            failed_count=len(failed_ids),
            failed_ids=failed_ids,
        ),
    )


@pooled_http
async def discover(q: str, fields: list[str], sort: str, date_from: date | None,
                   date_to: date | None, cursor: str | None, page_size: int,
                   progress: Callable[[dict], Awaitable[None]] | None = None) -> CatalogPage:
    # Only public source metadata is shared. Owner papers/notes never enter
    # this bounded cache. Bind every filter, page size, cursor and UTC day.
    identity = [q.strip(), sorted(set(fields)), sort, str(date_from), str(date_to),
                cursor, page_size, str(datetime.now(timezone.utc).date())]
    key = 'catalog-page-v6:' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    cached = _cache_read(key)
    if cached and time.time()-cached['fetched_at'] < gateway().policy().page_ttl_seconds:
        page = CatalogPage.model_validate_json(cached['payload'])
        page.cache_status = 'cached'
        gateway().count('https://export.arxiv.org/api/query', 'cache_hit')
        if progress:
            await progress({'type':'snapshot', 'papers':[p.model_dump() for p in page.papers],
                            'cache_status':'cached', 'fetched_at':page.fetched_at})
        return page
    try:
        async with asyncio.timeout(gateway().policy().search_timeout_seconds):
            page = await _discover_uncached(q, fields, sort, date_from, date_to, cursor, page_size, progress)
    except (TimeoutError, HTTPException) as error:
        if isinstance(error, HTTPException) and error.status_code != 503:
            raise
        if not cursor and sort == 'relevance':
            exact = cached_exact_titles(q, fields, str(date_from or date(1991,1,1)), str(date_to or datetime.now(timezone.utc).date()))
            if exact:
                fallback = CatalogPage(papers=[paper for paper, _ in exact[:page_size]], next_cursor=None,
                    has_more=False, total_candidates=None, scanned=0, cache_status='cached',
                    fetched_at=datetime.fromtimestamp(min(stamp for _, stamp in exact),timezone.utc).isoformat(),
                    warnings=['Full arXiv search is unavailable; showing verified exact-title cache matches only.'])
                if progress:
                    await progress({'type':'snapshot','papers':[paper.model_dump() for paper in fallback.papers],
                        'cache_status':'cached','fetched_at':fallback.fetched_at})
                return fallback
        if isinstance(error, HTTPException):
            raise
        gateway().count('https://export.arxiv.org/api/query', 'search_timeout')
        raise HTTPException(503, 'arXiv verification took too long. Confirmed papers remain visible; please retry shortly.', headers={'Retry-After': '15'}) from error
    if page.cache_status != 'stale' and page.html_checks.failed_count == 0 and not any('could not be checked' in warning for warning in page.warnings):
        # Cache lifetime starts on completion; original source dates remain in
        # the payload and are never relabelled as newly fetched metadata.
        _cache_write(key, page.model_dump_json())
    return page


@pooled_http
async def recheck_html_availability(paper_ids: list[str]) -> RecheckResponse:
    """Retry HTML edition verification only for a bounded list of temporarily failed paper IDs."""
    cleaned: list[str] = []
    for raw in paper_ids:
        pid = validate_id((raw or "").strip())
        if pid not in cleaned:
            cleaned.append(pid)
        if len(cleaned) >= 20:
            break
    if not cleaned:
        return RecheckResponse(checked_at=datetime.now(timezone.utc).isoformat())

    sem = asyncio.Semaphore(max(1, int(gateway().policy().html_concurrency)))
    verified: list[CatalogPaper] = []
    unavailable: list[str] = []
    failed: list[str] = []

    async def _recheck_one(pid: str) -> tuple[str, CatalogPaper | None, Literal["ok", "unavailable", "failed"]]:
        cached_paper = _cache_read("paper:" + pid)
        if cached_paper and time.time() - cached_paper["fetched_at"] < 86400:
            known = CatalogPaper.model_validate_json(cached_paper["payload"])
            if official_html_link(known.html_url, pid):
                return pid, known, "ok"
        shared = gateway().verified_paper(pid, max_age=86400)
        if shared:
            known = CatalogPaper.model_validate_json(shared["payload"])
            if official_html_link(known.html_url, pid):
                return pid, known, "ok"
        async with sem:
            cand_raw = _cache_read("cand:" + pid)
            cand_paper = CatalogPaper.model_validate_json(cand_raw["payload"]) if cand_raw else None
            try:
                abstract_doc = await fetch_document(f"{ARXIV}/abs/{pid}", ttl=86400)
            except HTTPException as exc:
                if exc.status_code == 404:
                    return pid, None, "unavailable"
                return pid, None, "failed"
            except TimeoutError:
                return pid, None, "failed"
            try:
                html_url = abstract_html_link(abstract_doc.body, pid)
            except HTTPException:
                return pid, None, "failed"
            if not html_url:
                return pid, None, "unavailable"
            if cand_paper is None:
                try:
                    cand_paper, _ = await abstract_record(pid)
                except HTTPException:
                    return pid, None, "failed"
            cand_paper.html_url = html_url
            _cache_write("paper:" + cand_paper.id, cand_paper.model_dump_json(), abstract_doc.fetched_at)
            gateway().remember_paper(cand_paper.model_dump(), normalized_title(cand_paper.title), abstract_doc.fetched_at)
            return pid, cand_paper, "ok"

    results = await asyncio.gather(*(_recheck_one(pid) for pid in cleaned))
    for pid, paper, outcome in results:
        if outcome == "ok" and paper is not None:
            verified.append(paper)
        elif outcome == "unavailable":
            unavailable.append(pid)
            _cache_write("nohtml:" + pid, "1")
            gateway().remember_unavailable(pid)
        else:
            failed.append(pid)

    return RecheckResponse(
        papers=verified,
        unavailable_ids=unavailable,
        failed_ids=failed,
        checked_at=datetime.now(timezone.utc).isoformat(),
    )


@pooled_http
async def get_catalog_paper(paper_id: str) -> CatalogPaper:
    validate_id(paper_id)
    from backend.app.research_metadata import sources, store
    if sources.enabled("STEM"):
        if version_id := store.resolve(paper_id):
            item = store.read(version_id)
            if item and item.version.external_id == paper_id and item.record.source == "arxiv":
                return sources.catalog_paper(item)
        # Direct Workspace links may arrive before an edition is registered.
        from backend.app.research_metadata.schemas import atom

        doc = await fetch_document(sources.API, {"id_list": paper_id}, ttl=86400)
        try:
            matches = atom(doc.body)
        except ValueError as exc:
            raise HTTPException(502, "invalid_metadata") from exc
        if not matches:
            raise HTTPException(404, "No arXiv record found for this edition.")
        if len(matches) != 1 or not matches_requested_id(matches[0].version.external_id, paper_id):
            raise HTTPException(502, "arXiv returned metadata for a different paper version.")
        store.register(matches[0])
        return sources.catalog_paper(matches[0])
    cached = _cache_read("paper:" + paper_id)
    if cached and time.time() - cached["fetched_at"] < 86400:
        return CatalogPaper.model_validate_json(cached["payload"])
    shared = gateway().verified_paper(paper_id, max_age=86400)
    if shared:
        known = CatalogPaper.model_validate_json(shared["payload"])
        if official_html_link(known.html_url, paper_id):
            return known
    try:
        doc = await fetch_document("https://export.arxiv.org/api/query", {"id_list": paper_id}, ttl=86400)
        papers, _ = parse_atom(doc.body)
    except HTTPException as error:
        if error.status_code != 503:
            raise
        paper, doc = await abstract_record(paper_id)
        papers = [paper] if CATEGORY_IDS.intersection(paper.categories) else []
    if not papers:
        raise HTTPException(404, "This paper is outside the CS/AI catalogue or could not be found.")
    paper = papers[0]
    if not matches_requested_id(paper.id,paper_id):
        raise HTTPException(502, "arXiv returned metadata for a different paper version.")
    proof_time = doc.fetched_at
    if not paper.html_url:
        abstract_doc = await fetch_document(paper.abstract_url, ttl=86400)
        paper.html_url = abstract_html_link(abstract_doc.body, paper.id)
        proof_time = min(proof_time, abstract_doc.fetched_at)
    if not paper.html_url:
        _cache_write("nohtml:" + paper.id, "1")
        gateway().remember_unavailable(paper.id)
        raise HTTPException(404, "arXiv does not advertise an HTML edition for this paper version.")
    _cache_write("paper:" + paper.id, paper.model_dump_json(), proof_time)
    gateway().remember_paper(paper.model_dump(), normalized_title(paper.title), proof_time)
    return paper
