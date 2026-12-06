"""Build a BM25 index and rank passages within one paper.

Accept chunked passages and a question. Return the lexical ranking for
B1, RRF fusion, and the product's BM25 fallback.
"""

import math
import re
from typing import List, Tuple
from rank_bm25 import BM25Okapi
from backend.app.core.schemas import PassageChunk


_GREEK_EXPANSIONS = {
    "α": "alpha",
    "β": "beta",
    "γ": "gamma",
    "δ": "delta",
    "∆": "delta",
    "θ": "theta",
    "λ": "lambda",
    "σ": "sigma",
    "ε": "epsilon",
    "ϵ": "epsilon",
    "µ": "mu",
    "μ": "mu",
    "π": "pi",
    "φ": "phi",
    "ϕ": "phi",
    "ω": "omega",
}


def tokenize_text(text: str) -> List[str]:
    """Tokenize query or passage, adding PDF de-hyphenation, small-caps, and math symbol tokens."""
    raw_tokens = [token.lower() for token in re.findall(r"\w+", text) if len(token) > 1]
    seen = set(raw_tokens)
    norm = re.sub(r"([A-Za-z])-\s+([A-Za-z])", r"\1\2", text)
    # Collapse PDF small-caps artifacts such as 'L IMITATIONS' or 'O PTIMAL R ANK'.
    for _ in range(2):
        norm = re.sub(r"\b([A-Z])\s+([A-Z]{2,})\b", r"\1\2", norm)
    for ch, name in _GREEK_EXPANSIONS.items():
        if ch in norm:
            norm = norm.replace(ch, f" {name} ")
    # Also separate glued Greek+Latin math tokens such as 'αr' -> 'alpha r'
    for name in set(_GREEK_EXPANSIONS.values()):
        norm = re.sub(rf"\b{name}([a-z0-9])\b", rf"{name} \1", norm)
    extra = [token.lower() for token in re.findall(r"\w+", norm) if len(token) > 1 and token.lower() not in seen]
    return raw_tokens + extra


class LuceneBM25(BM25Okapi):
    """BM25Okapi with Lucene/Elasticsearch positive IDF floor (prevents zero/negative IDF on small corpora)."""

    def _calc_idf(self, nd):
        for word, freq in nd.items():
            self.idf[word] = math.log(1.0 + (self.corpus_size - freq + 0.5) / (freq + 0.5))


class BM25Index:
    """In-memory BM25 index over a paper's passage chunks."""

    def __init__(self, chunks: List[PassageChunk], *, include_source_labels=False):
        self.chunks = chunks
        self.corpus = [
            tokenize_text(f'{c.section_path} {c.locator.element_id or ""} {c.text}' if include_source_labels else c.text)
            for c in chunks
        ]
        # Only initialize BM25 if corpus has non-empty documents
        if any(len(doc) > 0 for doc in self.corpus):
            self.model = LuceneBM25(self.corpus)
        else:
            self.model = None

    def search(self, query: str, top_k: int = 40) -> List[Tuple[PassageChunk, float]]:
        """Search chunks with BM25. Return sorted (chunk, score) list for scores > 0."""
        if not self.model or not self.chunks:
            return []

        query_tokens = tokenize_text(query)
        if not query_tokens:
            return []

        scores = self.model.get_scores(query_tokens)
        scored_pairs = [
            (self.chunks[i], float(scores[i]))
            for i in range(len(self.chunks))
            if scores[i] > 0.0
        ]

        # Sort descending by score, deterministic tie-breaking by paragraph_order and offset_start
        scored_pairs.sort(
            key=lambda x: (-x[1], x[0].paragraph_order, x[0].offset_start)
        )
        return scored_pairs[:top_k]
