"""Split long paragraphs while preserving their source lineage.

Accept arXiv or QASPER paragraphs and an E5 tokenizer or whitespace
fallback. Target about 400 tokens including the prefix, with room for
special tokens.

Assign deterministic subchunk IDs and text offsets. Keep
parent_passage_id so results and evaluation labels map to the same
original paragraph. For replay, use tokenizer resources already
available locally.
"""

from typing import List, Optional, Tuple
import re
from backend.app.core.schemas import ParagraphInput, PassageChunk, SourceLocation


def estimate_token_count(text: str) -> int:
    """Rough estimation of token count: approx 1.3 tokens per word or regex tokenization."""
    words = text.split()
    return int(len(words) * 1.3) + 1


def _split_text_spans(text: str, max_tokens: int) -> List[Tuple[int, int]]:
    """Partition text into contiguous (start, end) spans under max_tokens without dropping characters."""
    units: List[Tuple[int, int]] = []
    # Cover every character of `text`, including consecutive punctuation (e.g. ". .", "...") and newlines.
    for sent in re.finditer(r'.*?[.!?]+(?:\s+|$)|.+$', text, flags=re.DOTALL):
        s_start, s_end = sent.span()
        if s_end <= s_start:
            continue
        if estimate_token_count(text[s_start:s_end]) > max_tokens:
            for tok in re.finditer(r'\S+\s*|\s+', text[s_start:s_end]):
                u_start = s_start + tok.start()
                u_end = s_start + tok.end()
                if u_end > u_start:
                    units.append((u_start, u_end))
        else:
            units.append((s_start, s_end))
    return units


def chunk_paragraph(
    para: ParagraphInput,
    max_tokens: int = 400,
    tokenizer=None,
    paper_id: Optional[str] = None,
) -> List[PassageChunk]:
    """Split a paragraph into subchunks if it exceeds max_tokens."""
    text = para.text.strip()
    source_leading = len(para.text) - len(para.text.lstrip())
    locator = para.locator or SourceLocation(element_id=para.id)

    # Calculate token count
    if tokenizer is not None and hasattr(tokenizer, "encode"):
        tokens = tokenizer.encode(text)
        token_count = len(tokens)
    else:
        token_count = estimate_token_count(text)

    # If within limit, return a single passage chunk
    if token_count <= max_tokens:
        return [
            PassageChunk(
                passage_id=para.id,
                parent_passage_id=para.id,
                paper_id=paper_id,
                section_id=para.section_id,
                section_path=para.section_path,
                paragraph_order=para.paragraph_order,
                text=text,
                locator=locator,
                offset_start=source_leading,
                offset_end=source_leading + len(text),
                fingerprint=para.fingerprint,
            )
        ]

    units = _split_text_spans(text, max_tokens)
    chunks: List[PassageChunk] = []
    group_start: Optional[int] = None
    group_end = 0
    current_tokens = 0
    chunk_index = 0

    def emit_group(start: int, end: int) -> None:
        nonlocal chunk_index
        raw_slice = text[start:end]
        chunk_text = raw_slice.strip()
        if not chunk_text:
            return
        leading_ws = len(raw_slice) - len(raw_slice.lstrip())
        actual_start = start + leading_ws
        actual_end = actual_start + len(chunk_text)
        chunks.append(
            PassageChunk(
                passage_id=f"{para.id}:c{chunk_index}",
                parent_passage_id=para.id,
                paper_id=paper_id,
                section_id=para.section_id,
                section_path=para.section_path,
                paragraph_order=para.paragraph_order,
                text=chunk_text,
                locator=locator,
                offset_start=source_leading + actual_start,
                offset_end=source_leading + actual_end,
                fingerprint=para.fingerprint,
            )
        )
        chunk_index += 1

    for u_start, u_end in units:
        u_text = text[u_start:u_end]
        u_tokens = estimate_token_count(u_text) if u_text.strip() else 0
        if group_start is not None and text[group_start:group_end].strip() and (current_tokens + u_tokens > max_tokens):
            emit_group(group_start, group_end)
            group_start = u_start
            group_end = u_end
            current_tokens = u_tokens
        else:
            if group_start is None:
                group_start = u_start
            group_end = u_end
            current_tokens += u_tokens

    if group_start is not None:
        emit_group(group_start, group_end)

    return chunks


def chunk_paper(
    paragraphs: List[ParagraphInput],
    max_tokens: int = 400,
    tokenizer=None,
    paper_id: Optional[str] = None,
) -> List[PassageChunk]:
    """Chunk all paragraphs of a paper, preserving document order."""
    all_chunks: List[PassageChunk] = []
    for para in paragraphs:
        chunks = chunk_paragraph(para, max_tokens=max_tokens, tokenizer=tokenizer, paper_id=paper_id)
        all_chunks.extend(chunks)
    return all_chunks
