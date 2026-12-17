"""Layout-preserving PDF table page supplementation for Provided Papers.

Clean production port of D1-Balanced (adapter.py:LayoutPipeline).
Preserves strict owner_id, source_version, and pack_evidence() exact-chunk invariants:
- Never modifies or weakens pack_evidence() exact-chunk validation.
- Verifies paper ownership via get_paper_status(paper_id, owner_id) before any PDF access.
- Binds owner_id, paper_id, and source_version into both EvidenceSpan and its span_id hash.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
import hashlib
from pathlib import Path
import re
import time
from typing import Any, Awaitable, Callable, List, Optional, Tuple

from backend.app.agent.schemas import EvidenceSpan, EvidenceView
from backend.app.core.config import get_settings
from backend.app.core.schemas import EvidenceItem, PassageChunk, SourceLocation
from backend.app.retrieval.context import _view, digest
from backend.app.retrieval.evidence_focus import tokens as focus_tokens
from backend.app.retrieval.external_fulltext import fetch_arxiv_pdf_pages, validate_arxiv_id

QUANTITATIVE_TABLE_RE = re.compile(
    r"\b(?:tables?|accuracy|precision|rank|recall|performance|score|bleu|median|"
    r"highest|lowest|best|worst|total|number|difference|f1|results?|faster|rate|wer|percentage)\b|"
    r"%|"
    r"(?:bảng|độ chính xác|kết quả|điểm số|chỉ số|cao nhất|thấp nhất|tốt nhất|tệ nhất|"
    r"chênh lệch|tỷ lệ|tỉ lệ|phần trăm|số liệu)",
    re.I,
)

_TARGET_TABLE_RE = re.compile(r"\b(?:table|bảng)\s+([ivxlcdm]+|\d+)\b", re.I)
_PAGE_TABLE_HEAD_RE = re.compile(r"^\s*table\s+([ivxlcdm]+|\d+)\b", re.I | re.M)
_PAGE_SECTION_RE = re.compile(r"page[_\s]+(\d+)", re.I)
_VERSION_RE = re.compile(r"^v[1-9]\d*$")


def needs_layout_table(question: str) -> bool:
    """Return True when the question asks for table or quantitative/numeric results (EN + VI)."""
    return bool(QUANTITATIVE_TABLE_RE.search(question or ""))


def _extract_page_number(section_id: Optional[str], section_path: Optional[str]) -> Optional[int]:
    for raw in (section_id or "", section_path or ""):
        match = _PAGE_SECTION_RE.search(raw)
        if match:
            try:
                page = int(match.group(1))
                if page > 0:
                    return page
            except ValueError:
                continue
    return None


async def build_layout_table_span(
    *,
    question: str,
    items: List[EvidenceItem],
    chunks: List[PassageChunk],
    paper_id: str,
    owner_id: str,
    source_version: str,
    deadline: Optional[float] = None,
    settings: Any = None,
    pdf_pages_loader: Optional[Callable[..., Awaitable[Tuple[List[str], str]]]] = None,
) -> Optional[EvidenceSpan]:
    """Build an owner-scoped, layout-preserving PDF table page span for quantitative questions."""
    from backend.app.cache.paper_store import get_paper_status

    cfg_settings = settings or get_settings()
    ret_cfg = cfg_settings.retrieval
    if not ret_cfg.enable_layout_tables or not needs_layout_table(question):
        return None
    if cfg_settings.mock_providers and pdf_pages_loader is None:
        return None

    # Strict ownership guard: never read or emit a layout span for an unowned/foreign paper.
    status = get_paper_status(paper_id, owner_id)
    if not status or not status.lexical_ready or status.version != source_version:
        return None
    if any(chunk.paper_id and chunk.paper_id != paper_id for chunk in chunks):
        return None

    try:
        base_arxiv_id = validate_arxiv_id(status.arxiv_id)
    except ValueError:
        return None

    # Unversioned PDFs can change independently of the indexed HTML.
    if not _VERSION_RE.fullmatch(source_version):
        return None
    embedded_version = re.search(r"v\d+$", base_arxiv_id)
    if embedded_version and embedded_version.group() != source_version:
        return None
    versioned_id = base_arxiv_id if embedded_version else base_arxiv_id + source_version

    timeout_cap = min(float(ret_cfg.layout_table_timeout_seconds), 12.0)
    if deadline is not None:
        remaining = deadline - time.monotonic() - 5.0
        if remaining <= 0.5:
            return None
        timeout_cap = min(timeout_cap, remaining)

    loader = pdf_pages_loader or fetch_arxiv_pdf_pages
    async with asyncio.timeout(timeout_cap):
        pages, _ = await loader(
            versioned_id,
            cache_dir=Path(ret_cfg.pdf_cache_dir),
            timeout_seconds=timeout_cap,
        )
    current = get_paper_status(paper_id, owner_id)
    if not pages or not current or not current.lexical_ready or (
        current.arxiv_id, current.version
    ) != (status.arxiv_id, source_version):
        return None

    words = focus_tokens(question)
    targets = {m.group(1).lower() for m in _TARGET_TABLE_RE.finditer(question or "")}

    # Gather page votes and mentioned table labels from top retrieved items.
    votes: dict[int, float] = defaultdict(float)
    mentioned_labels: dict[str, float] = defaultdict(float)
    for idx, item in enumerate(items[:14]):
        if item.paper_id and item.paper_id != paper_id:
            continue
        weight = 1.0 / (1.0 + idx * 0.4)
        page = _extract_page_number(item.section_id, item.section_path)
        if page is not None:
            votes[page] += weight
        for match in _TARGET_TABLE_RE.finditer(item.text or ""):
            mentioned_labels[match.group(1).lower()] += weight

    options: list[tuple[float, int, str, str]] = []
    for page_num, page_text in enumerate(pages, start=1):
        cleaned = page_text.strip("\f\n")
        if not cleaned or len(cleaned) > 14_000 or len(re.findall(r"\d+", cleaned)) < 6:
            continue
        relevance = len(words & focus_tokens(cleaned[:600]))
        for match in _PAGE_TABLE_HEAD_RE.finditer(cleaned):
            label = match.group(1).lower()
            if targets and label not in targets:
                continue
            label_vote = mentioned_labels.get(label, 0.0)
            if page_num not in votes and label_vote <= 0.0 and relevance < 2 and not targets:
                continue
            score = votes[page_num] + label_vote + 0.45 * relevance
            options.append((score, page_num, label, cleaned))

    if not options:
        return None

    _, best_page, best_label, cleaned = max(options, key=lambda row: (row[0], -row[1]))
    parent_id = f"layout_p{best_page}_t{best_label}"
    text_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    span_hash = digest([owner_id, paper_id, source_version, parent_id, text_hash])[:8]
    page_url = f"https://arxiv.org/pdf/{versioned_id}#page={best_page}"
    return EvidenceSpan(
        span_id=f"sp_{span_hash}",
        paper_id=paper_id,
        owner_id=owner_id,
        source_version=source_version,
        parent_passage_id=parent_id,
        offset_start=0,
        offset_end=len(cleaned),
        text=cleaned,
        text_hash=text_hash,
        locator=SourceLocation(element_id=parent_id, xpath=page_url),
        section_id=f"page_{best_page}",
        section_path=f"Complete PDF page {best_page} • Table {best_label.upper()}",
        source_type="paper",
        source_title=status.title,
        source_url=page_url,
    )


def attach_layout_table_span(
    paper_view: EvidenceView,
    layout_span: EvidenceSpan,
    *,
    paper_id: str,
    owner_id: str,
    source_version: str,
    config: Any,
) -> EvidenceView:
    """Attach a verified layout-preserving table span to paper_view without weakening pack_evidence().

    Strictly validates owner_id, paper_id, source_version, and source_type=='paper',
    then places layout_span at index 0 while respecting max_context_bytes,
    max_unique_parent_evidence, and max_spans.
    """
    if (
        layout_span.owner_id != owner_id
        or layout_span.paper_id != paper_id
        or layout_span.source_version != source_version
        or layout_span.source_type != "paper"
    ):
        raise ValueError("Evidence scope/version mismatch")

    for existing in paper_view.spans:
        if (existing.owner_id, existing.paper_id, existing.source_version) != (
            owner_id,
            paper_id,
            source_version,
        ):
            raise ValueError("Evidence scope/version mismatch")

    if any(s.span_id == layout_span.span_id for s in paper_view.spans):
        return paper_view

    # If the layout span alone exceeds the byte budget, keep paper_view unchanged.
    if _view([layout_span]).token_estimate > config.max_context_bytes:
        return paper_view

    spans: List[EvidenceSpan] = [layout_span]
    truncated = paper_view.truncated
    for span in paper_view.spans:
        parents = {s.parent_passage_id for s in spans}
        if (
            len(spans) >= config.max_spans
            or (
                span.parent_passage_id not in parents
                and len(parents) >= config.max_unique_parent_evidence
            )
            or _view([*spans, span]).token_estimate > config.max_context_bytes
        ):
            truncated = True
            continue
        spans.append(span)
    return _view(spans, truncated)
