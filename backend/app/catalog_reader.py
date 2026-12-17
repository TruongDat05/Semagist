"""Preserve arXiv HTML, figures and MathML in a strictly sanitised web reader.

Source scripts, unsafe styles, embeds and active controls never enter our DOM.
Paragraphs share the existing ingest/RAG contract; no second answering engine.
"""

import asyncio
from collections import deque
from contextvars import copy_context
from dataclasses import dataclass, field
from datetime import datetime, timezone
import base64
import hashlib
import re
from urllib.parse import urljoin, urlsplit
from weakref import WeakKeyDictionary

from bs4 import BeautifulSoup, Comment, Tag
from fastapi import HTTPException
from pydantic import BaseModel

from backend.app import policy
from backend.app.policy import arxiv as arxiv_rights
from backend.app.cache.runtime import DerivedCache, singleflight
from backend.app.catalog import (
    CatalogPaper, abstract_record, fetch_document, get_catalog_paper, matches_requested_id,
    official_html_link, validate_id,
)
from backend.app.core.config import get_settings
from backend.app.core.http import pooled_http
from backend.app.core.schemas import PaperIngestRequest, ParagraphInput, SectionInput, SourceLocation
from backend.app.retrieval.arxiv_gateway import gateway

_HTML = set("article section div p span h1 h2 h3 h4 h5 h6 a abbr b strong i em u s small sup sub "
            "code pre blockquote ul ol li dl dt dd figure figcaption img table thead tbody tfoot tr td th "
            "caption colgroup col hr br cite q mark time kbd var samp ins del bdi bdo wbr details summary".split())
_MATH = set("math semantics annotation annotation-xml mrow mi mn mo ms mtext mspace mfrac msqrt mroot mstyle merror "
            "mpadded mphantom mfenced menclose msub msup msubsup munder mover munderover mmultiscripts "
            "mprescripts none mtable mtr mtd mlabeledtr".split())
_SVG = set("svg g defs path circle ellipse line polyline polygon rect text tspan textpath use symbol image "
           "clippath mask pattern marker lineargradient radialgradient stop title desc foreignobject switch".split())
_DROP = set("script style link meta base iframe frame frameset object embed form input button textarea select "
            "option canvas noscript template audio video source portal".split())
_ATTRS = set("class title lang dir colspan rowspan span scope headers start value reversed display alttext "
             "mathvariant stretchy fence separator accent accentunder largeop movablelimits symmetric maxsize minsize form "
             "columnalign rowalign columnspan rowspacing columnspacing notation width height depth voffset overflow intent xmlns "
             "lspace rspace linethickness scriptlevel displaystyle encoding".split())
_ATTRS |= set("viewbox preserveaspectratio d x y x1 y1 x2 y2 cx cy r rx ry points transform fill stroke "
              "stroke-width stroke-linecap stroke-linejoin stroke-dasharray fill-rule clip-rule opacity "
              "fill-opacity stroke-opacity clip-path mask marker-start marker-mid marker-end offset "
              "stop-color stop-opacity gradientunits gradienttransform patternunits patterntransform "
              "patterncontentunits markerwidth markerheight markerunits spreadmethod refx refy orient "
              "dx dy textlength lengthadjust startoffset text-anchor dominant-baseline "
              "mathsize mathcolor mathbackground columnlines rowlines frame framespacing equalrows "
              "equalcolumns rowspan columnspacing aria-label aria-labelledby aria-describedby role".split())
_STYLE_PROPERTIES = set("width height min-width max-width min-height max-height aspect-ratio vertical-align "
                        "text-align text-indent white-space font-size font-weight font-style font-family "
                        "color background-color display overflow transform transform-origin margin margin-top margin-right margin-bottom margin-left "
                        "padding padding-top padding-right padding-bottom padding-left border border-top "
                        "border-right border-bottom border-left border-width border-style border-color "
                        "list-style-type --ltx-fg-color --ltx-bg-color --ltx-border-color "
                        "--ltx-fo-width --ltx-fo-height --ltx-fo-depth".split())
_STYLE_PROPERTIES |= set("fill stroke stroke-width stroke-linecap stroke-linejoin stroke-dasharray "
                         "opacity fill-opacity stroke-opacity stop-color stop-opacity clip-path mask "
                         "--ltx-stroke-color --ltx-fill-color".split())
_SECTION_SELECTOR = ".ltx_abstract, .ltx_section, .ltx_subsection, .ltx_subsubsection, .ltx_appendix, section[id]"


class ReaderDocument(BaseModel):
    paper: CatalogPaper
    content_html: str
    sections: list[dict[str, str]]
    ingest: PaperIngestRequest
    fetched_at: str
    cache_status: str
    license_url: str | None = None
    ai_allowed: bool = True


def _table_source_text(table: Tag) -> str:
    """Serialize the source grid without losing empty or merged cells.

    Flattening whitespace erases which hyperparameter column an ablation
    changes. Repeat merged source headers into their occupied grid positions;
    preserve blank cells instead of shifting the following metric left.
    """
    rows, pending = [], {}
    def extent(cell, attr):
        try:
            return max(1, min(64, int(cell.get(attr, 1))))
        except (ValueError, TypeError):
            return 1
    for row in table.find_all('tr'):
        if row.find_parent('table') is not table:
            continue
        values = {col: text for col, (text, _) in pending.items()}
        pending = {col: (text, left-1) for col, (text, left) in pending.items() if left > 1}
        col = 0
        for cell in row.find_all(['td', 'th'], recursive=False):
            while col in values:
                col += 1
            text = _source_text(cell)
            width, height = extent(cell, 'colspan'), extent(cell, 'rowspan')
            for position in range(col, col+width):
                values[position] = text
                if height > 1:
                    pending[position] = (text, height-1)
            col += width
        if values:
            rows.append([values.get(i, '') for i in range(max(values)+1)])
    width = max(map(len, rows), default=0)
    return '\n'.join('| ' + ' | '.join(row + ['']*(width-len(row))) + ' |' for row in rows)


def _source_text(element: Tag) -> str:
    # Traverse the existing tree once; reparsing every paragraph dominated large HTML papers.
    parts = []
    def collect(node):
        if isinstance(node,Comment):
            return
        if isinstance(node,str):
            parts.append(str(node).strip())
            return
        if node.name == "annotation":
            return
        if node.name == "math" and node.get("alttext"):
            parts.append(" $" + str(node["alttext"]) + "$ ")
            return
        if node.name == 'table':
            parts.append('\n' + _table_source_text(node) + '\n')
            return
        for child in node.children:
            collect(child)
    collect(element)
    text = ' '.join(parts)
    if element.name == 'table' or element.select_one('table'):
        return '\n'.join(' '.join(line.split()) for line in text.split('\n') if line.strip())
    return ' '.join(text.split())



def safe_style(style: str) -> str:
    """Retain source typography/figure geometry without overlays or URL-bearing CSS."""
    declarations = []
    for declaration in style.split(';'):
        name, separator, value = declaration.partition(':')
        name, value = name.strip().lower(), value.strip()
        fragment = re.fullmatch(r'url\(#([A-Za-z0-9_.:-]+)\)',value)
        if separator and name in {'fill','stroke','clip-path','mask'} and fragment:
            declarations.append(name+':url(#pl-'+fragment[1]+')')
            continue
        if (separator and name in _STYLE_PROPERTIES and
            re.fullmatch(r'[A-Za-z0-9#.,%()+*/\s-]+',value) and
            not re.search(r'(?:url|expression|attr|image|paint)\s*\(',value,re.I) and
            all(re.fullmatch(r'--[A-Za-z0-9_-]+', ref.strip()) for ref in re.findall(r'var\(([^)]*)\)', value, re.I)) and
            (value.lower().count('var(') == len(re.findall(r'var\(([^)]*)\)', value, re.I)))):
            declarations.append(name+':'+value)
    return ';'.join(declarations)


_ALLOWED_IMAGE_HOSTS = frozenset({'arxiv.org', 'www.arxiv.org', 'static.arxiv.org', 'export.arxiv.org'})


def _resolve_asset_url(raw: str, html_url: str, base_href: str | None = None) -> str:
    cleaned = (raw or '').strip()
    if not cleaned:
        return ''
    base = urljoin(html_url.rstrip('/'), base_href.strip()) if base_href and base_href.strip() else html_url.rstrip('/')
    return urljoin(base, cleaned)


def _first_srcset_candidate(srcset: str) -> str:
    for entry in (srcset or '').split(','):
        candidate = entry.strip().split()[0] if entry.strip() else ''
        if candidate:
            return candidate
    return ''


def image_url(raw: str, html_url: str, base_href: str | None = None) -> str | None:
    if not raw:
        return None
    raw = raw.strip()
    inline = re.fullmatch(r'data:image/(png|jpeg|gif|webp);base64,([A-Za-z0-9+/=]+)', raw)
    if inline:
        try:
            data = base64.b64decode(inline[2], validate=True)
        except ValueError:
            return None
        signatures = {'png': data.startswith(b'\x89PNG\r\n\x1a\n'), 'jpeg': data.startswith(b'\xff\xd8\xff'),
            'gif': data.startswith((b'GIF87a', b'GIF89a')), 'webp': data.startswith(b'RIFF') and data[8:12] == b'WEBP'}
        return raw if len(data) <= 4 * 1024 * 1024 and signatures[inline[1]] else None
    url = _resolve_asset_url(raw, html_url, base_href=base_href)
    parsed = urlsplit(url)
    return url if parsed.scheme == 'https' and parsed.netloc in _ALLOWED_IMAGE_HOSTS else None


_URL_SPLIT_RE = re.compile(r'([A-Za-z0-9)\]:])(https?://)')
_BARE_URL_RE = re.compile(r'(https?://[^\s<>"\'\])]+[^\s<>"\'\]).,;:])')
_GENERIC_ALT_RE = re.compile(r'^(?:\[?uncaptioned image\]?|refer to caption|vector figure;\s*refer to caption)$', re.I)


def _clean_alt(raw: str | None, *, default: str = "Paper figure") -> str:
    val = (raw or "").strip()
    if not val or _GENERIC_ALT_RE.fullmatch(val):
        return default
    return val


def _normalize_text_urls(article: Tag, soup: BeautifulSoup) -> None:
    """Separate concatenated labels from bare URLs (from stripped custom macros) and linkify them."""
    skip_parents = {"a", "code", "pre", "math", "svg", "script", "style"}
    for text_node in list(article.find_all(string=True)):
        if isinstance(text_node, Comment):
            continue
        raw = str(text_node)
        if "http://" not in raw and "https://" not in raw:
            continue
        if any(parent.name in skip_parents for parent in text_node.parents if isinstance(parent, Tag)):
            continue
        spaced = _URL_SPLIT_RE.sub(r'\1 \2', raw)
        parts = _BARE_URL_RE.split(spaced)
        if len(parts) == 1:
            if spaced != raw:
                text_node.replace_with(spaced)
            continue
        replacement_nodes = []
        for idx, part in enumerate(parts):
            if not part:
                continue
            if idx % 2 == 1:
                parsed = urlsplit(part)
                if parsed.scheme in {"http", "https"} and parsed.netloc and not parsed.username and not parsed.password:
                    link = soup.new_tag("a", href=part, rel="noopener noreferrer", target="_blank")
                    link.string = part
                    replacement_nodes.append(link)
                    continue
            replacement_nodes.append(part)
        if replacement_nodes:
            for item in replacement_nodes:
                text_node.insert_before(item)
            text_node.extract()


def sanitize_article(body: str, html_url: str) -> Tag:
    soup = BeautifulSoup(body, "html.parser")
    base_tag = soup.select_one("head base[href], base[href]")
    base_href = str(base_tag.get("href", "")).strip() if base_tag else None
    article = soup.select_one("article.ltx_document, .ltx_document")
    if not article:
        raise HTTPException(502, "arXiv returned a page without a readable HTML article.")
    for node in list(article.find_all(string=lambda text: isinstance(text, Comment))):
        node.extract()
    for node in list(article.select("nav, .ltx_page_header, .ltx_page_footer, .ltx_ERROR")):
        node.decompose()
    for node in list(article.select("span.fas, span.far, span.fab, span.fa, i.fas, i.far, i.fab, i.fa")):
        if not node.get_text(strip=True) and not node.find(True):
            node.decompose()
    _normalize_text_urls(article, soup)
    for node in list(article.find_all(True)):
        if not node.name:  # Parent may have been removed together with children.
            continue
        # arXiv serves many vector figures as objects. Display their image data
        # without importing an active embedded document or losing the figure.
        if node.name == 'object' and (
            node.get('type') == 'image/svg+xml'
            or str(node.get('data', '')).lower().split('?')[0].endswith('.svg')
        ):
            fallback_alt = _clean_alt(node.get('aria-label') or node.get_text(' ', strip=True), default='Paper figure')
            data_url = node.get('data', '')
            node.clear()
            node.name = 'img'
            node['src'] = data_url
            node['alt'] = fallback_alt
        if node.name in _DROP:
            node.decompose()
            continue
        if node.name not in _HTML | _MATH | _SVG:
            node.unwrap()
            continue
        attrs = dict(node.attrs)
        node.attrs = {k: v for k, v in attrs.items() if k in _ATTRS}
        # Disallow CSS function/URL values even in MathML presentation attributes.
        for key in list(node.attrs):
            fragment = re.fullmatch(r'url\(#([A-Za-z0-9_.:-]+)\)',str(node[key]))
            if fragment and node.name in _SVG:
                node[key] = 'url(#pl-'+fragment[1]+')'
            elif key != "alttext" and re.search(r"url\s*\(|[<>{}]", str(node[key]), re.I):
                del node[key]
        style = safe_style(str(attrs.get('style','')))
        if style:
            node['style'] = style
        if 'ltx_note' in attrs.get('class',[]) and 'ltx_note_frontmatter' not in attrs.get('class',[]):
            node['tabindex'] = '0'
            node['role'] = 'button'
            node['aria-label'] = 'Show paper note'
            node['aria-expanded'] = 'false'
        if attrs.get("id"):
            node["id"] = "pl-" + str(attrs["id"])
        for name in ('headers','aria-labelledby','aria-describedby'):
            if name in attrs:
                tokens = attrs[name] if isinstance(attrs[name],list) else str(attrs[name]).split()
                node[name] = ' '.join('pl-'+token for token in tokens)
        if node.name in {'use','textpath'}:
            target = str(attrs.get('href') or attrs.get('xlink:href') or '')
            if re.fullmatch(r'#[A-Za-z0-9_.:-]+',target):
                node['href'] = '#pl-'+target[1:]
        if node.name == 'image':
            href = image_url(str(attrs.get('href') or attrs.get('xlink:href') or ''), html_url, base_href=base_href)
            if not href:
                node.decompose()
                continue
            node['href'] = href
            node['referrerpolicy'] = 'no-referrer'
        if node.name == "a":
            raw = str(attrs.get("href", "")).strip()
            if raw.startswith("#"):
                node["href"] = "#pl-" + raw[1:]
            elif raw.lower().startswith("mailto:"):
                addr = raw[7:].split("?", 1)[0].strip()
                if not addr:
                    text_val = node.get_text("", strip=True)
                    m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text_val)
                    if m:
                        addr = m.group(0)
                if addr and not re.search(r"[\s<>\"']", addr) and "@" in addr:
                    node["href"] = f"mailto:{addr}"
            else:
                url = _resolve_asset_url(raw, html_url, base_href=base_href)
                parts = urlsplit(url)
                if parts.scheme in {"http", "https"} and not parts.username and not parts.password:
                    node["href"] = url
                    node["rel"] = "noopener noreferrer"
                    node["target"] = "_blank"
        if node.name == "img":
            raw_src = str(attrs.get('src') or '').strip() or _first_srcset_candidate(str(attrs.get('srcset') or ''))
            src = image_url(raw_src, html_url, base_href=base_href)
            if not src:
                node.decompose()
                continue
            node["src"] = src
            node["alt"] = _clean_alt(str(attrs.get("alt") or ""), default="Paper figure")
            node["decoding"] = "async"
            node["referrerpolicy"] = "no-referrer"
            # Preserve exact pixel sizing for small inline icons (e.g., GitHub/HuggingFace 14x14 badges)
            # so responsive figure rules (`width: auto; max-width: 100%`) cannot inflate them.
            if not node.find_parent("figure"):
                w_raw, h_raw = str(attrs.get("width") or "").strip(), str(attrs.get("height") or "").strip()
                try:
                    w_val, h_val = float(w_raw), float(h_raw) if h_raw else float(w_raw)
                except ValueError:
                    w_val, h_val = 0.0, 0.0
                if 0 < w_val <= 64 and 0 < h_val <= 64:
                    existing_classes = list(node.get("class") or [])
                    if "pl-inline-icon" not in existing_classes:
                        existing_classes.append("pl-inline-icon")
                    node["class"] = existing_classes
                    node["alt"] = ""
                    prefix_style = f"width:{w_val:g}px;height:{h_val:g}px;display:inline-block;vertical-align:-0.125em"
                    node["style"] = f"{prefix_style};{node['style']}" if node.get("style") else prefix_style
    # The article itself is handled separately by find_all above.
    article.attrs = {"class": article.get('class',['ltx_document'])}
    return article


def parse_reader(paper: CatalogPaper, body: str, fetched_at: float, cache_status: str) -> ReaderDocument:
    article = sanitize_article(body, paper.html_url)
    sections: list[SectionInput] = []
    for index, section in enumerate(article.select(_SECTION_SELECTOR)):
        section_id = str(section.get("id") or f"pl-section-{index}")
        section["id"] = section_id
        title = section.select_one("h2, h3, h4, h5, .ltx_title")
        heading = "Abstract" if "ltx_abstract" in section.get("class", []) else _source_text(title) if title else f"Section {index + 1}"
        sections.append(SectionInput(id=section_id, heading=heading, path=heading, order=index))
    if not sections:
        sections = [SectionInput(id="pl-body", heading="Paper", path="Paper", order=0)]
    section_map = {s.id: s for s in sections}
    paragraphs = []
    for element in article.select("p, .ltx_p, .ltx_equation, .ltx_equationgroup, figure"):
        if element.find_parent(class_="ltx_bibliography"):
            continue
        if element.find_parent(["figure"]) or element.find_parent(class_=["ltx_equation", "ltx_equationgroup"]):
            continue
        if element.name != "figure" and "ltx_equation" not in element.get("class", []) and "ltx_equationgroup" not in element.get("class", []) and element.select_one("p, .ltx_p, .ltx_equation, .ltx_equationgroup, figure"):
            continue
        text = _source_text(element)
        if len(text) < 15:
            continue
        element_id = str(element.get("id") or f"pl-paragraph-{len(paragraphs)}")
        element["id"] = element_id
        parent = element.find_parent(lambda node: isinstance(node, Tag) and node.get("id") in section_map)
        section = section_map[str(parent["id"])] if parent else sections[0]
        caption = element.select_one('figcaption') if element.name == 'figure' else None
        label = re.search(r'\b(?:Figure|Fig\.)\s*([sS]?\d+)\b', _source_text(caption), re.I) if caption else None
        images = list(dict.fromkeys(str(img['src']) for img in element.select('img[src]')))[:3] if label else []
        paragraphs.append(ParagraphInput(
            id=element_id, section_id=section.id, section_path=section.path, order=len(paragraphs),
            text=text, source_locator=SourceLocation(element_id=element_id,
                figure_label=f'Figure {label[1]}' if label else None, image_urls=images),
            fingerprint=hashlib.sha256(text.encode()).hexdigest(),
            has_math=element.select_one("math") is not None,
            has_table=element.select_one("table") is not None,
        ))
    if not paragraphs:
        raise HTTPException(502, "This HTML edition has no readable text. Open the original on arXiv.")
    base_id = re.sub(r"v\d+$", "", paper.id)
    version = paper.id[len(base_id):] or "unknown"
    ingest = PaperIngestRequest(
        title=paper.title, arxiv_id=base_id, version=version, canonical_url=paper.html_url,
        parser_version=PARSER_VERSION, sections=sections, paragraphs=paragraphs,
    )
    return ReaderDocument(
        paper=paper, content_html=str(article),
        sections=[{"id": s.id, "heading": s.heading} for s in sections], ingest=ingest,
        fetched_at=datetime.fromtimestamp(fetched_at, timezone.utc).isoformat(), cache_status=cache_status,
    )


PARSER_VERSION = "web-html-1.3"
READER_CACHE_MAX_BYTES = 64 * 1024 * 1024
READER_CACHE_MAX_ENTRIES = 64
READER_CACHE_TTL_SECONDS = 3600
READER_PARSE_MAX_CONCURRENT = 2
READER_PARSE_MAX_QUEUED = 8

_reader_cache = DerivedCache(
    "reader",
    max_bytes=READER_CACHE_MAX_BYTES,
    max_entries=READER_CACHE_MAX_ENTRIES,
    ttl=READER_CACHE_TTL_SECONDS,
)


def _reader_cache_key(paper: CatalogPaper, body: str) -> tuple[str, str, str, str, str]:
    # Keyed by paper/version, canonical HTML URL & title, source content hash, and parser version.
    return (
        paper.id,
        paper.html_url,
        paper.title,
        hashlib.sha256(body.encode("utf-8")).hexdigest(),
        PARSER_VERSION,
    )


@dataclass
class _LoopParseState:
    active: int = 0
    waiters: deque[asyncio.Future[None]] = field(default_factory=deque)


class _ParseGate:
    """Bound concurrent CPU-heavy HTML parses and waiting queue per event loop."""

    def __init__(self, max_concurrent: int, max_queued: int):
        self.max_concurrent = max_concurrent
        self.max_queued = max_queued
        self._loops: WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopParseState] = WeakKeyDictionary()

    def _state(self, loop: asyncio.AbstractEventLoop | None = None) -> _LoopParseState:
        target = loop or asyncio.get_running_loop()
        state = self._loops.get(target)
        if state is None:
            state = _LoopParseState()
            self._loops[target] = state
        return state

    @property
    def active(self) -> int:
        return self._state().active

    @property
    def queued(self) -> int:
        return len(self._state().waiters)

    def _release(self, state: _LoopParseState) -> None:
        while state.waiters and state.active <= self.max_concurrent:
            waiter = state.waiters.popleft()
            if not waiter.done():
                waiter.set_result(None)
                return
        state.active = max(0, state.active - 1)

    async def run(self, func, *args):
        # ponytail: single-process GIL-bound cap; raise or offload to worker pool if parsing moves off-GIL.
        loop = asyncio.get_running_loop()
        state = self._state(loop)
        if state.active < self.max_concurrent:
            state.active += 1
        elif len(state.waiters) >= self.max_queued:
            raise HTTPException(503, "Reader parser is busy. Please retry shortly.", headers={"Retry-After": "2"})
        else:
            fut = loop.create_future()
            state.waiters.append(fut)
            try:
                await fut
            except BaseException:
                if not fut.done() or fut.cancelled():
                    try:
                        state.waiters.remove(fut)
                    except ValueError:
                        pass
                else:
                    self._release(state)
                raise

        released = False

        def release_once() -> None:
            nonlocal released
            if not released:
                released = True
                self._release(state)

        try:
            thread_fut = loop.run_in_executor(None, func, *args)
        except BaseException:
            release_once()
            raise

        def on_done(done_fut) -> None:
            if not done_fut.cancelled():
                done_fut.exception()
            release_once()

        thread_fut.add_done_callback(on_done)
        try:
            return await asyncio.shield(thread_fut)
        finally:
            if thread_fut.done():
                release_once()


_parse_gate = _ParseGate(READER_PARSE_MAX_CONCURRENT, READER_PARSE_MAX_QUEUED)


_READER_ACTIONS = arxiv_rights.ACTIONS


@pooled_http
async def _load_reader(paper_id: str, paper: CatalogPaper | None = None) -> ReaderDocument:
    paper = paper or await get_catalog_paper(paper_id)
    if not matches_requested_id(paper.id, paper_id):
        raise HTTPException(502, "Reader metadata does not match the requested edition.")
    policy.require(paper.id, *_READER_ACTIONS)
    if not paper.html_url:
        # OAI records do not advertise HTML availability. Resolve only on demand.
        advertised, _ = await abstract_record(paper.id)
        if advertised.id != paper.id or not advertised.html_url:
            raise HTTPException(404, "html_unavailable")
        paper = paper.model_copy(update={"html_url": advertised.html_url})
        policy.require(paper.id, *_READER_ACTIONS)
    if official_html_link(paper.html_url, paper.id) != paper.html_url:
        raise HTTPException(502, "Reader metadata does not match the requested edition.")
    doc = await fetch_document(paper.html_url, ttl=86400)
    policy.require(paper.id, *_READER_ACTIONS)
    cache_key = _reader_cache_key(paper, doc.body)
    persist_key = f"{cache_key[0]}:{cache_key[4]}:{cache_key[3][:24]}"
    fetched_iso = datetime.fromtimestamp(doc.fetched_at, timezone.utc).isoformat()
    cached = _reader_cache.get(cache_key)
    if cached is not None:
        return cached.model_copy(update={"paper": paper, "fetched_at": fetched_iso, "cache_status": doc.state})

    def parse_current() -> ReaderDocument:
        # The parse queue may outlive a grant.
        policy.require(paper.id, *_READER_ACTIONS)
        return parse_reader(paper, doc.body, doc.fetched_at, doc.state)

    async def _parse_and_store() -> ReaderDocument:
        hit = _reader_cache.get(cache_key)
        if hit is not None:
            return hit
        persisted = await asyncio.to_thread(gateway().cached_reader, persist_key)
        policy.require(paper.id, *_READER_ACTIONS)
        if persisted:
            try:
                loaded = ReaderDocument.model_validate_json(persisted)
                if (loaded.paper.id == paper.id and loaded.ingest.title == paper.title
                        and loaded.ingest.canonical_url == paper.html_url
                        and loaded.ingest.arxiv_id + loaded.ingest.version == paper.id
                        and loaded.ingest.parser_version == PARSER_VERSION):
                    _reader_cache[cache_key] = loaded
                    return loaded
            except ValueError:
                pass
        parsed = await _parse_gate.run(copy_context().run, parse_current)
        policy.require(paper.id, *_READER_ACTIONS)
        _reader_cache[cache_key] = parsed
        try:
            await asyncio.to_thread(gateway().store_reader, persist_key, parsed.model_dump_json(), doc.fetched_at)
        except Exception:
            pass
        return parsed

    parsed = await singleflight(("reader-parse", cache_key), _parse_and_store)
    return parsed.model_copy(update={"paper": paper, "fetched_at": fetched_iso, "cache_status": doc.state})


async def get_reader(paper_id: str) -> ReaderDocument:
    validate_id(paper_id)
    proof = None
    if arxiv_rights.workspace_enabled():
        if re.search(r"v[1-9]\d*$", paper_id):
            policy.require(paper_id, *_READER_ACTIONS)
        if not policy.has_operator_grant(paper_id, *_READER_ACTIONS):
            proof = await arxiv_rights.resolve_workspace(paper_id)
    if proof is None and not policy.allowed(paper_id, *_READER_ACTIONS):
        proof = await arxiv_rights.resolve(paper_id)
        if not proof:
            raise HTTPException(403, "edition_permission_required")
    with arxiv_rights.reading(proof):
        resolved_id = proof[0].id if proof else paper_id
        policy.require(resolved_id, *_READER_ACTIONS)
        result = await singleflight(
            ("reader", get_settings().db_path, resolved_id),
            lambda: _load_reader(resolved_id, proof[0]) if proof else _load_reader(paper_id),
        )
        policy.require(result.paper.id, *_READER_ACTIONS)
        ai_ok = policy.allowed(
            result.paper.id, "cache", "index", "ai", "external", "quote", "embed"
        )
        return result.model_copy(
            update={
                "license_url": proof[1] if proof else None,
                "ai_allowed": ai_ok,
            }
        )
