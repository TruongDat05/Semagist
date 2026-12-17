"""Discovery early full-text reading (arXiv HTML primary, disk-cached PDF fallback).

Clean production port of D1-Balanced (Semagist v1.0) early full-text and targeted
PDF page reading. Never imports from research/ and always degrades gracefully to
the verified abstract when full-text retrieval fails or times out.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, List, Optional, Tuple
import unicodedata
import uuid

import httpx

from backend.app.agent.progress import operation
from backend.app.cache.runtime import DerivedCache, singleflight
from backend.app.core.http import retry_delay
from backend.app.retrieval.arxiv_gateway import gateway
from backend.app.agent.schemas import EvidenceSpan
from backend.app.core.config import get_settings
from backend.app.core.schemas import SourceLocation
from backend.app.retrieval.bm25 import BM25Index
from backend.app.retrieval.context import digest, make_span

_html_chunks = DerivedCache("external-html-chunks", max_entries=128, max_bytes=128 * 1024**2, ttl=86400)

DETAIL_QUERY_RE = re.compile(
    r"\b(?:what|why|how|compare|explain|describe|differences?|contrast|"
    r"which .{0,40}(?:method|model|dataset|result)|architecture|mechanism|"
    r"limitations?|specific|specifically|trained|training|achieve[ds]?|"
    r"reported|higher|lower|performance|improvement|features?|results?|"
    r"experiment\w*|empirical\w*|formulation|characteristics?|benchmark\w*|"
    r"accuracy|evaluation|metric\w*|hypothesi[sz]\w*|evidence|using|"
    r"proposal|propose|follow.up|analysis|detail\w*|condition\w*|dataset\w*|"
    r"strategy|strategies)\b|"
    r"(?:tại sao|vì sao|như thế nào|làm sao|ra sao|so sánh|đối chiếu|"
    r"giải thích|mô tả|khác biệt|khác nhau|kiến trúc|cơ chế|hạn chế|"
    r"nhược điểm|cụ thể|chi tiết|huấn luyện|đạt được|báo cáo|cao hơn|"
    r"thấp hơn|hiệu năng|hiệu suất|cải thiện|kết quả|thực nghiệm|thí nghiệm|"
    r"công thức|đặc điểm|độ chính xác|đánh giá|chỉ số|giả thuyết|bằng chứng|"
    r"đề xuất|phân tích|điều kiện|tập dữ liệu|bộ dữ liệu|chiến lược|"
    r"bảng|phương trình|số liệu)",
    re.I,
)

_ARXIV_ID_RE = re.compile(r"^(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v[1-9]\d*)?$", re.ASCII)
_LABEL_QUERY_RE = re.compile(
    r"\b(table|bảng|figure|fig\.?|hình|equation|eq\.?|phương trình)\s*\(?([A-Za-z]?\d+)\)?",
    re.I,
)
_MAX_PDF_BYTES = 25_000_000
_MAX_PDF_TEXT_CHARS = 4_000_000
_MAX_PDF_PAGES = 80


def needs_early_fulltext(question: str) -> bool:
    """Return True when the question asks for technical/experimental details (EN + VI)."""
    return bool(DETAIL_QUERY_RE.search(question or "") or _LABEL_QUERY_RE.search(question or ""))


def validate_arxiv_id(raw_id: str) -> str:
    """Validate and return a canonical arXiv identifier (with optional vN suffix)."""
    clean = (raw_id or "").strip().removeprefix("arxiv:")
    if len(clean) > 80 or not _ARXIV_ID_RE.fullmatch(clean):
        raise ValueError(f"Invalid official arXiv identifier: {raw_id!r}")
    return clean


def safe_arxiv_filename(arxiv_id: str) -> str:
    """Convert a validated arXiv identifier into a traversal-safe filename stem."""
    clean = validate_arxiv_id(arxiv_id)
    return clean.replace("/", "__")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    _atomic_write_bytes(path, raw)


def _file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


async def _download_arxiv_pdf(arxiv_id: str, timeout_seconds: float) -> bytes:
    """Download an official arXiv PDF with strict host, size, and magic-byte checks."""
    clean = validate_arxiv_id(arxiv_id)
    url = f"https://arxiv.org/pdf/{clean}"
    timeout = httpx.Timeout(max(1.0, timeout_seconds), connect=min(5.0, max(1.0, timeout_seconds)))
    gate = gateway()
    async with asyncio.timeout(timeout_seconds), gate.slot(url):
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            async with client.stream(
                "GET",
                url,
                headers={"User-Agent": "Semagist/1.0 (arXiv research full-text reader)"},
            ) as response:
                gate.response(url, response.status_code, retry_delay(response, 0, maximum=86400))
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    body.extend(chunk)
                    if len(body) > _MAX_PDF_BYTES:
                        raise ValueError("arXiv PDF exceeds bounded download size")
    if not body.startswith(b"%PDF"):
        raise ValueError("Downloaded arXiv payload is not a valid PDF")
    return bytes(body)


def _extract_pdf_layout_pages(pdf_path: Path, timeout_seconds: float) -> list[str]:
    from threading import Timer

    command = ["pdftotext", "-layout", "-enc", "UTF-8", "-f", "1", "-l",
               str(_MAX_PDF_PAGES), str(pdf_path.resolve()), "-"]
    # Bound stdout before decoding. Poppler errors never enter the answer or logs.
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        timer = Timer(timeout_seconds, proc.kill)
        timer.start()
        try:
            raw = proc.stdout.read(4 * _MAX_PDF_TEXT_CHARS + 1)
            if len(raw) > 4 * _MAX_PDF_TEXT_CHARS:
                proc.kill()
                raise ValueError("Extracted PDF text exceeds bounded size")
            if proc.wait():
                raise ValueError("PDF extraction failed or timed out")
        finally:
            timer.cancel()
    text = unicodedata.normalize("NFC", raw.decode("utf-8", errors="replace").replace("\r\n", "\n"))
    if len(text) > _MAX_PDF_TEXT_CHARS:
        raise ValueError("Extracted PDF text exceeds bounded size")
    return text.split("\f")[:_MAX_PDF_PAGES]


def _cached_pages(path: Path, clean: str, pdf_sha: str) -> list[str] | None:
    try:
        saved = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(saved, dict) or saved.get("arxiv_id") != clean or saved.get("pdf_sha256") != pdf_sha:
        return None
    pages = saved.get("pages")
    if (isinstance(pages, list) and len(pages) <= _MAX_PDF_PAGES
            and all(isinstance(page, str) for page in pages)
            and sum(map(len, pages)) <= _MAX_PDF_TEXT_CHARS and saved.get("pages_sha256") == digest(pages)):
        return pages
    return None


async def fetch_arxiv_pdf_pages(
    arxiv_id: str,
    *,
    cache_dir: Path,
    timeout_seconds: float = 12.0,
    pdf_fetcher: Optional[Callable[[str, float], Awaitable[bytes]]] = None,
) -> Tuple[List[str], str]:
    """Read an existing PDF. Only an explicitly injected loader can supply missing bytes."""
    clean = validate_arxiv_id(arxiv_id)
    from backend.app import policy
    policy.require(clean, "fetch", "cache", "parse")
    budget = min(float(timeout_seconds), 30.0)
    deadline = time.monotonic() + budget
    async with asyncio.timeout(budget):
        return await singleflight(
            ("arxiv-pdf", str(cache_dir.resolve()), clean, id(pdf_fetcher)),
            lambda: _load_pdf_pages(clean, cache_dir, deadline, pdf_fetcher),
        )


async def _load_pdf_pages(clean, cache_dir, deadline, pdf_fetcher):
    safe_name = safe_arxiv_filename(clean)
    pdf_path = Path(cache_dir) / "pdfs" / f"{safe_name}.pdf"

    versioned = re.search(r"v\d+$", clean)
    if (not pdf_path.is_file() or not 4 <= pdf_path.stat().st_size <= _MAX_PDF_BYTES
            or (not versioned and time.time() - pdf_path.stat().st_mtime >= 86400)):
        remaining = deadline - time.monotonic()
        if remaining <= 0.2:
            raise TimeoutError("PDF download budget exhausted")
        if pdf_fetcher is None:
            raise FileNotFoundError("No cached PDF for this edition")
        raw_pdf = await pdf_fetcher(clean, remaining)
        if not raw_pdf.startswith(b"%PDF"):
            raise ValueError("Downloaded payload did not return PDF content")
        if len(raw_pdf) > _MAX_PDF_BYTES:
            raise ValueError("arXiv PDF exceeds bounded download size")
        await asyncio.to_thread(_atomic_write_bytes, pdf_path, raw_pdf)

    pdf_sha = await asyncio.to_thread(_file_sha256, pdf_path)
    pages_cache = Path(cache_dir) / "selective_pages" / f"{digest([clean, pdf_sha, 'layout-80-v1'])}.json"

    if pages_cache.is_file() and pages_cache.stat().st_size <= 6 * _MAX_PDF_TEXT_CHARS + 1024:
        cached = await asyncio.to_thread(_cached_pages, pages_cache, clean, pdf_sha)
        if cached is not None:
            return cached, pdf_sha

    remaining = deadline - time.monotonic()
    if remaining <= 0.2:
        raise TimeoutError("PDF text extraction budget exhausted")
    pages = await asyncio.wait_for(
        asyncio.to_thread(_extract_pdf_layout_pages, pdf_path, remaining),
        timeout=max(0.5, remaining),
    )
    await asyncio.to_thread(
        _atomic_write_json,
        pages_cache,
        {
            "arxiv_id": clean,
            "pdf_sha256": pdf_sha,
            "pages": pages,
            "pages_sha256": digest(pages),
            "page_limit": _MAX_PDF_PAGES,
        },
    )
    return pages, pdf_sha


def find_labeled_page(pages: List[str], label: str, number: str) -> Optional[int]:
    """Locate the 1-indexed page containing the actual caption for Table/Figure/Equation N."""
    aliases = {
        "table": r"Table",
        "bảng": r"Table",
        "figure": r"(?:Figure|Fig\.?)",
        "hình": r"(?:Figure|Fig\.?)",
        "equation": r"(?:Equation|Eq\.?)",
        "phương trình": r"(?:Equation|Eq\.?)",
    }
    norm = label.strip().lower()
    if norm.startswith("eq"):
        norm = "equation"
    elif norm.startswith("fig"):
        norm = "figure"
    alias = aliases.get(norm, re.escape(norm))
    token = rf"{alias}\s*\(?{re.escape(number)}\)?(?=\W|$)"
    mention = re.compile(rf"\b{token}", re.I)
    caption = re.compile(rf"^\s*{token}\s*[:.]", re.I | re.M)
    anchored = re.compile(rf"^\s*{token}", re.I | re.M)

    candidates: list[tuple[tuple[int, int, int], int]] = []
    for page_num, text in enumerate(pages, start=1):
        if not text or not mention.search(text):
            continue
        strength = 2 if caption.search(text) else 1 if anchored.search(text) else 0
        candidates.append(((strength, len(re.findall(r"\d", text)), -page_num), page_num))
    if not candidates:
        return None
    return max(candidates, key=lambda pair: pair[0])[1]


def select_pdf_pages(
    pages: List[str],
    query: str,
    *,
    top_k: int = 3,
    max_page_chars: int = 20_000,
) -> List[Tuple[int, str, float]]:
    """Select up to top_k PDF pages using BM25 plus explicit Table/Figure/Equation boosts."""
    page_docs = [
        SimpleNamespace(
            passage_id=f"page{page_num}",
            parent_passage_id=f"page{page_num}",
            section_path=f"Complete PDF page {page_num}",
            paragraph_order=page_num,
            offset_start=0,
            offset_end=len(text),
            text=text,
        )
        for page_num, text in enumerate(pages, start=1)
        if text and text.strip() and len(text.strip("\f\n")) <= max_page_chars
    ]
    if not page_docs or top_k <= 0:
        return []

    ranked = BM25Index(page_docs).search(query, top_k=top_k)
    preferred: list[tuple[Any, float]] = []
    for label, number in _LABEL_QUERY_RE.findall(query or "")[:2]:
        target_page = find_labeled_page(pages, label, number)
        if target_page is not None:
            for doc in page_docs:
                if doc.paragraph_order == target_page:
                    preferred.append((doc, 2.0))

    merged: dict[str, tuple[Any, float]] = {}
    for doc, score in [*preferred, *ranked]:
        merged.setdefault(doc.passage_id, (doc, float(score)))

    return [(doc.paragraph_order, doc.text.strip("\f\n"), score)
            for doc, score in list(merged.values())[:top_k]]


async def read_external_fulltext(
    paper: Any,
    query: str,
    owner_id: str,
    on_event: Optional[Callable[[dict[str, Any]], Any]],
    deadline: float,
    *,
    settings: Any = None,
    html_fetcher: Optional[Callable[[str, int], Awaitable[Any]]] = None,
    pdf_pages_loader: Optional[Callable[..., Awaitable[Tuple[List[str], str]]]] = None,
) -> List[EvidenceSpan]:
    """Read official arXiv HTML first, falling back to disk-cached arXiv PDF pages (<=12s/paper)."""
    from backend.app.agent.research import comparison_context_chunks
    from backend.app.catalog import CatalogPaper, fetch_document
    from backend.app.catalog_reader import _parse_gate, _reader_cache_key, parse_reader
    from backend.app.retrieval.chunking import chunk_paper

    cfg_settings = settings or get_settings()
    if cfg_settings.mock_providers and html_fetcher is None and pdf_pages_loader is None:
        return []

    raw_id = getattr(paper, "paper_id", "") or ""
    if not raw_id.startswith("arxiv:"):
        return []
    try:
        arxiv_id = validate_arxiv_id(raw_id)
        from backend.app import policy
        actions = ("fetch", "cache", "parse", "ai", "external", "quote")
        if not policy.allowed(arxiv_id, *actions):
            return []
    except ValueError:
        return []

    policy.track(arxiv_id, *actions)
    ret_cfg = cfg_settings.retrieval
    per_paper_cap = min(float(ret_cfg.discovery_fulltext_timeout_seconds), 12.0)
    remaining_turn = deadline - time.monotonic() - 5.0
    if remaining_turn <= 0.5:
        return []
    paper_budget = min(per_paper_cap, remaining_turn)
    paper_deadline = time.monotonic() + paper_budget

    spans: List[EvidenceSpan] = []
    try:
        with operation(
            on_event,
            "comparing_papers",
            "Reading full text of " + paper.title + "…",
            operation_id="external-" + paper.paper_id,
            completed=lambda: (
                f"Extracted {len(spans)} full-text passages from {paper.title}."
                if spans
                else f"Using abstract for {paper.title}."
            ),
        ):
            # Step 1: Prefer official arXiv HTML
            html_budget = (
                min(paper_budget * 2 / 3, 8.0) if ret_cfg.enable_pdf_fulltext_fallback else paper_budget
            )
            try:
                async with asyncio.timeout(max(0.1, html_budget)):
                    html_url = f"https://arxiv.org/html/{arxiv_id}"
                    fetcher = html_fetcher or fetch_document
                    doc = await fetcher(html_url, ttl=86400)
                    metadata = CatalogPaper(
                        id=arxiv_id,
                        title=paper.title,
                        authors=paper.authors,
                        abstract=paper.abstract,
                        published=str(paper.year or ""),
                        categories=[],
                        primary_category="",
                        html_url=html_url,
                        abstract_url=paper.url,
                    )
                    policy.require(arxiv_id, *actions)
                    key = (cfg_settings.db_path, owner_id, _reader_cache_key(metadata, doc.body))
                    def parse_and_rank():
                        cached = _html_chunks.get(key)
                        if cached is None:
                            document = parse_reader(metadata, doc.body, doc.fetched_at, doc.state)
                            chunks = chunk_paper(document.ingest.paragraphs, paper_id=paper.paper_id)
                            cached = (chunks, BM25Index(chunks, include_source_labels=True))
                            _html_chunks[key] = cached
                        chunks, bm25 = cached
                        ranked = [chunk for chunk, _ in bm25.search(query, top_k=8)]
                        return comparison_context_chunks(
                            chunks, ranked, query, top_k=3, question=query, include_abstract=False
                        )

                    selected = await _parse_gate.run(parse_and_rank)
                    policy.require(arxiv_id, *actions)
                for chunk in selected:
                    span = make_span(chunk, paper.paper_id, owner_id, arxiv_id)
                    fragment = span.locator.element_id
                    source_url = html_url + (
                        "#" + fragment.removeprefix("pl-") if fragment else ""
                    )
                    cmp_parent = "cmp_" + digest(paper.paper_id)[:12] + "_" + span.parent_passage_id
                    cmp_hash = digest([owner_id, paper.paper_id, cmp_parent, span.text_hash])[:8]
                    spans.append(
                        span.model_copy(
                            update={
                                "span_id": f"sp_{cmp_hash}",
                                "parent_passage_id": cmp_parent,
                                "source_type": "comparison",
                                "source_title": paper.title,
                                "source_url": source_url,
                                "section_path": "External full text: " + paper.title + " / " + span.section_path,
                            }
                        )
                    )
                if spans:
                    return spans
            except asyncio.CancelledError:
                raise
            except Exception:
                spans = []

            # Step 2: Fallback to disk-cached arXiv PDF + BM25 top-3 pages
            if not ret_cfg.enable_pdf_fulltext_fallback:
                return []
            pdf_remaining = paper_deadline - time.monotonic()
            if pdf_remaining <= 0.5:
                return []
            cache_dir = Path(ret_cfg.pdf_cache_dir)
            loader = pdf_pages_loader or fetch_arxiv_pdf_pages
            async with asyncio.timeout(pdf_remaining):
                pages, pdf_sha = await loader(
                    arxiv_id, cache_dir=cache_dir, timeout_seconds=pdf_remaining,
                )
                chosen_pages = await _parse_gate.run(select_pdf_pages, pages, query)
            for page_num, page_text, _ in chosen_pages:
                text_hash = hashlib.sha256(page_text.encode("utf-8")).hexdigest()
                cmp_parent = f"cmp_{digest(paper.paper_id)[:12]}_page{page_num}"
                cmp_hash = digest([owner_id, paper.paper_id, cmp_parent, text_hash])[:8]
                page_url = f"https://arxiv.org/pdf/{arxiv_id}#page={page_num}"
                spans.append(
                    EvidenceSpan(
                        span_id=f"sp_{cmp_hash}",
                        paper_id=paper.paper_id,
                        owner_id=owner_id,
                        source_version=f"arxiv-pdf:{pdf_sha[:16]}",
                        parent_passage_id=cmp_parent,
                        offset_start=0,
                        offset_end=len(page_text),
                        text=page_text,
                        text_hash=text_hash,
                        locator=SourceLocation(element_id=f"page-{page_num}", xpath=page_url),
                        section_id=f"page_{page_num}",
                        section_path=f"External full text: {paper.title} / PDF page {page_num}",
                        source_type="comparison",
                        source_title=paper.title,
                        source_url=page_url,
                    )
                )
            return spans
    except asyncio.CancelledError:
        raise
    except Exception:
        return []  # Verified abstract remains available for this source.
