"""Section-aware evidence focus and candidate rescue for Provided Papers.

Clean production port of D1-Balanced (cand_A1/focus.py + adapter.py).
Intentionally excludes AgentHop graph_order / \\nOptions: stripping.
Operates on PassageChunk tuples before group_chunks_by_parent() so
contributing_chunks and pack_evidence() exact-chunk invariants remain intact.
"""

from __future__ import annotations

import re
from typing import List, Set, Tuple

from backend.app.core.schemas import PassageChunk

STOPWORDS: frozenset[str] = frozenset(
    "the that their these this from which where using what with how does they "
    "paper seed method between through were about both into when would results based".split()
)

_DEMAND_SPECS: tuple[tuple[str, frozenset[str]], ...] = (
    (
        r"result|compar|measur|outperform|improv|evaluat|ablat|accuracy|score|table|%|gain|f1|bleu|rouge|cost|gap|performance|"
        r"model|family|families|backbone|ood|shift|budget|audit|8k|8192|oom|memory|latency|speedup|"
        r"kết quả|so sánh|đánh giá|độ chính xác|điểm|bảng|hiệu năng|hiệu suất|cải thiện|chỉ số|mô hình|ngân sách|dịch chuyển|bộ nhớ|tốc độ",
        frozenset("experiment evaluation results ablation analysis table setup".split()),
    ),
    (
        r"why|motivat|limitation|failure|assumption|challenge|drawback|ood|shift|criti|"
        r"tại sao|vì sao|động lực|hạn chế|nhược điểm|giả định|thách thức|phản biện|rủi ro",
        frozenset("introduction motivation discussion limitation conclusion".split()),
    ),
    (
        r"how|mechanism|objective|equation|architect|train|algorithm|procedure|module|design|deriv|proof|theorem|bound|guarantee|stop|"
        r"như thế nào|cơ chế|phương trình|công thức|kiến trúc|huấn luyện|thuật toán|thiết kế|chứng minh|định lý|bảo đảm",
        frozenset("method methodology approach model architecture training algorithm formulation problem theory".split()),
    ),
    (
        r"data|split|protocol|benchmark|hyperparam|audit|sample|backbone|"
        r"dữ liệu|tập dữ liệu|bộ dữ liệu|siêu tham số|quy trình|kiểm toán",
        frozenset("dataset setup implementation details experiment benchmark".split()),
    ),
)

_TABLE_MENTION_RE = re.compile(r"\btable\s+(?:[a-z]?\d+|[ivxlcdm]+)\b", re.I)
_EQ_MENTION_RE = re.compile(r"\b(?:eq\.?|equation|theorem|lemma|proposition)\s*\(?\d+\)?|\$\$", re.I)
_DECIMAL_RE = re.compile(r"\d+\.\d+")


def tokens(text: str) -> Set[str]:
    """Extract lowercase alphanumeric tokens excluding generic paper stopwords."""
    return set(re.findall(r"[^\W_]+", (text or "").lower())) - STOPWORDS


def demands(question: str) -> List[Set[str]]:
    """Infer target paper section headings from question intent cues (EN + VI)."""
    q = (question or "").lower()
    out: List[Set[str]] = []
    for cues, headings in _DEMAND_SPECS:
        if re.search(cues, q):
            out.append(set(headings))
    return out


def priority(section_path: str, text: str, qwords: Set[str], needs: List[Set[str]], parent_id: str = "") -> float:
    """Score a passage by query overlap, section-heading alignment, and numeric/table/equation signals."""
    title = tokens(section_path or "")
    hits = tokens(text) & qwords
    numeric = bool(needs and "table" in needs[0])
    math_need = any("algorithm" in d or "theory" in d for d in needs)
    is_table = numeric and (
        len(_DECIMAL_RE.findall(text or "")) >= 3
        or (text or "").count("|") >= 6
        or bool(re.search(r"\.T\d+", parent_id or ""))
    )
    is_equation = math_need and (
        bool(re.search(r"\.E\d+", parent_id or ""))
        or bool(_EQ_MENTION_RE.search(text or ""))
    )
    heading_bonus = max((1.6 * bool(title & d) for d in needs), default=0.0)
    return (
        min(len(hits), 12) * 0.18
        + 0.7 * bool(title & qwords)
        + heading_bonus
        + 1.7 * bool(is_table)
        + 1.2 * bool(is_equation)
        + 0.9 * bool(numeric and _TABLE_MENTION_RE.search(text or ""))
    )


def _chunk_focus_kind(chunk: PassageChunk) -> str:
    pid = chunk.parent_passage_id or ""
    if re.search(r"\.T\d+", pid) or (chunk.text or "").count("|") >= 6:
        return "table"
    if re.search(r"\.E\d+", pid) or "$$" in (chunk.text or ""):
        return "equation"
    return "prose"


def rescue_section_candidates(
    question: str,
    chunks: List[PassageChunk],
    scored_chunks: List[Tuple[PassageChunk, float]],
    *,
    max_replace: int = 10,
) -> List[Tuple[PassageChunk, float]]:
    """Locally scan missed high-priority sections/tables/equations and admit them into the tail of the rerank pool.

    Preserves exact PassageChunk objects from `chunks` so contributing_chunks and
    pack_evidence() exact-chunk invariants remain untouched.
    """
    if not chunks or len(scored_chunks) < 4:
        return scored_chunks

    terms = tokens(question)
    needs = demands(question)
    existing_parents = {c.parent_passage_id for c, _ in scored_chunks}
    by_section_kind: dict[tuple[str, str, str], tuple[float, PassageChunk]] = {}
    for chunk in chunks:
        if chunk.parent_passage_id in existing_parents:
            continue
        kind = _chunk_focus_kind(chunk)
        key = (chunk.section_path, chunk.section_id, kind)
        sc = priority(chunk.section_path, chunk.text, terms, needs, chunk.parent_passage_id)
        prev = by_section_kind.get(key)
        if prev is None or sc > prev[0]:
            by_section_kind[key] = (sc, chunk)

    top_sections = sorted(by_section_kind.values(), key=lambda pair: (-pair[0], pair[1].paragraph_order))
    add = [
        (chunk, 0.0)
        for sc, chunk in top_sections
        if sc >= 2.0
    ]
    n = min(len(add), max(len(scored_chunks) // 4, 4), max_replace)
    if not n:
        return scored_chunks
    updated = list(scored_chunks)
    updated[-n:] = add[:n]
    return updated


def section_rank_chunks(
    question: str,
    scored_chunks: List[Tuple[PassageChunk, float]],
) -> List[Tuple[PassageChunk, float]]:
    """Re-order post-rerank PassageChunk tuples using section priority with rank decay (-0.19 * i).

    Keeps original PassageChunk objects and scores intact so group_chunks_by_parent()
    preserves exact contributing_chunks.
    """
    if len(scored_chunks) <= 1:
        return scored_chunks
    needs = demands(question)
    terms = tokens(question)
    ranked = [
        (priority(chunk.section_path, chunk.text, terms, needs, chunk.parent_passage_id) - 0.19 * idx, idx, chunk, raw_score)
        for idx, (chunk, raw_score) in enumerate(scored_chunks)
    ]
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [(chunk, raw_score) for _, _, chunk, raw_score in ranked]
