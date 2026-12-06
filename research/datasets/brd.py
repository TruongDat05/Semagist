"""BRD v1 dataset schemas, source adapter, validation, and freeze checks.

Converts the pinned 10-paper arXiv requirements corpus into full-document
PaperIngestRequest records with a sidecar PDF-page coordinate map, validates
input/gold isolation, and enforces split/family/provenance/hash invariants.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.core.schemas import (
    PaperIngestRequest,
    ParagraphInput,
    PassageChunk,
    SectionInput,
    SourceLocation,
)
from backend.app.ingest import compute_content_hash, validate_paper_limits
from backend.app.retrieval.chunking import chunk_paper

BRD_DATASET_VERSION = "brd_v1"
EXPECTED_BRD_SHA256 = "4e277fe20278c9eac1fe9a6cf82655a82fdf348a8703e9c3b35dd5ae2332c332"
EXPECTED_CORPUS_MANIFEST_SHA256 = "66f8d5d143fbc55b7da4dc1e17680f5fecd9662ff563e9e8807114ec3a1f3f0e"
EXPECTED_CORPUS_EVIDENCE_SHA256 = "3b0466af31e482e411a11f045720a1a55638786b39c4e156425ae8fa9d68807d"

FORBIDDEN_INPUT_GOLD_KEYS = frozenset({
    "expected_facts",
    "answerability",
    "common_errors",
    "rubric_scores",
    "rubric_score",
    "gold_evidence_selection",
    "acceptable_behaviors",
    "forbidden_claims",
    "support_sets",
    "expected_skills",
    "expected_scope",
    "expected_intent",
    "gold_paper_id",
    "gold",
})

TWO_COLUMN_PAPERS = frozenset({"1512.03385v1", "2109.07958v2"})

# Reviewed canonical transcriptions verified against original PDF page renderings.
# Keyed by (arxiv_versioned_id, pdf_page, anchor_substring).
# Covers full source blocks without adding answer-specific explanations.
CANONICAL_BLOCK_TRANSCODINGS: List[Dict[str, Any]] = [
    {
        "paper_id": "1412.6980v9",
        "pdf_page": 2,
        "anchor": "Algorithm 1: Adam",
        "canonical_text": (
            "Algorithm 1: Adam, our proposed algorithm for stochastic optimization. See section 2 for details, "
            "and for a slightly more efficient (but less clear) order of computation. g_t^2 indicates the elementwise "
            "square g_t ⊙ g_t. Good default settings for the tested machine learning problems are α = 0.001, "
            "β_1 = 0.9, β_2 = 0.999 and ε = 10^{-8}. All operations on vectors are element-wise. With β_1^t and β_2^t "
            "we denote β_1 and β_2 to the power t.\n"
            "Require: α: Stepsize\n"
            "Require: β_1, β_2 ∈ [0, 1): Exponential decay rates for the moment estimates\n"
            "Require: f(θ): Stochastic objective function with parameters θ\n"
            "Require: θ_0: Initial parameter vector\n"
            "  m_0 ← 0 (Initialize 1st moment vector)\n"
            "  v_0 ← 0 (Initialize 2nd moment vector)\n"
            "  t ← 0 (Initialize timestep)\n"
            "  while θ_t not converged do\n"
            "    t ← t + 1\n"
            "    g_t ← ∇_θ f_t(θ_{t-1}) (Get gradients w.r.t. stochastic objective at timestep t)\n"
            "    m_t ← β_1 · m_{t-1} + (1 - β_1) · g_t (Update biased first moment estimate)\n"
            "    v_t ← β_2 · v_{t-1} + (1 - β_2) · g_t^2 (Update biased second raw moment estimate)\n"
            "    \\widehat{m}_t ← m_t / (1 - β_1^t) (Compute bias-corrected first moment estimate)\n"
            "    \\widehat{v}_t ← v_t / (1 - β_2^t) (Compute bias-corrected second raw moment estimate)\n"
            "    θ_t ← θ_{t-1} - α · \\widehat{m}_t / (\\sqrt{\\widehat{v}_t} + ε) (Update parameters)\n"
            "  end while\n"
            "  return θ_t (Resulting parameters)"
        ),
    },
    {
        "paper_id": "1412.6980v9",
        "pdf_page": 3,
        "anchor": "3 INITIALIZATION BIAS CORRECTION",
        "canonical_text": (
            "3 INITIALIZATION BIAS CORRECTION\n"
            "As explained in section 2, Adam utilizes initialization bias correction terms. We will here derive "
            "the term for the second moment estimate; the derivation for the first moment estimate is completely "
            "analogous. Let g be the gradient of the stochastic objective f, and we wish to estimate its second "
            "raw moment (uncentered variance) using an exponential moving average of the squared gradient, "
            "with decay rate β_2. Let g_1, ..., g_T be the gradients at subsequent timesteps, each a draw from an "
            "underlying gradient distribution g_t ~ p(g_t). Let us initialize the exponential moving average as "
            "v_0 = 0 (a vector of zeros). First note that the update at timestep t of the exponential moving average "
            "v_t = β_2 · v_{t-1} + (1 - β_2) · g_t^2 (where g_t^2 indicates the elementwise square g_t ⊙ g_t) can be written as "
            "a function of the gradients at all previous timesteps:\n"
            "  v_t = (1 - β_2) \\sum_{i=1}^t β_2^{t-i} · g_i^2   (1)\n"
            "We wish to know how E[v_t], the expected value of the exponential moving average at timestep t, "
            "relates to the true second moment E[g_t^2], so we can correct for the discrepancy between the two. "
            "Taking expectations of the left-hand and right-hand sides of eq. (1):\n"
            "  E[v_t] = E[(1 - β_2) \\sum_{i=1}^t β_2^{t-i} · g_i^2]   (2)\n"
            "         = E[g_t^2] · (1 - β_2) \\sum_{i=1}^t β_2^{t-i} + ζ   (3)\n"
            "         = E[g_t^2] · (1 - β_2^t) + ζ   (4)\n"
            "where ζ = 0 if the true second moment E[g_i^2] is stationary; otherwise ζ can be kept small since "
            "the exponential decay rate β_1 [note: β_2 in the moment EMA] can (and should) be chosen such that the exponential moving average "
            "assigns small weights to gradients too far in the past. What is left is the term (1 - β_2^t) which is "
            "caused by initializing the running average with zeros. In algorithm 1 we therefore divide by this "
            "term to correct the initialization bias."
        ),
    },
    {
        "paper_id": "1312.6114v10",
        "pdf_page": 3,
        "anchor": "2.2   The variational bound",
        "canonical_text": (
            "2.2 The variational bound\n"
            "The marginal likelihood is composed of a sum over the marginal likelihoods of individual datapoints "
            "\\log p_θ(x^{(1)}, ..., x^{(N)}) = \\sum_{i=1}^N \\log p_θ(x^{(i)}), which can each be rewritten as:\n"
            "  \\log p_θ(x^{(i)}) = D_{KL}(q_φ(z|x^{(i)}) || p_θ(z|x^{(i)})) + L(θ, φ; x^{(i)})   (1)\n"
            "The first RHS term is the KL divergence of the approximate from the true posterior. Since this "
            "KL-divergence is non-negative, the second RHS term L(θ, φ; x^{(i)}) is called the (variational) lower "
            "bound on the marginal likelihood of datapoint i, and can be written as:\n"
            "  \\log p_θ(x^{(i)}) ≥ L(θ, φ; x^{(i)}) = E_{q_φ(z|x)}[-\\log q_φ(z|x) + \\log p_θ(x, z)]   (2)\n"
            "which can also be written as:\n"
            "  L(θ, φ; x^{(i)}) = -D_{KL}(q_φ(z|x^{(i)}) || p_θ(z)) + E_{q_φ(z|x^{(i)})}[\\log p_θ(x^{(i)}|z)]   (3)"
        ),
    },
    {
        "paper_id": "1312.6114v10",
        "pdf_page": 5,
        "anchor": "univariate Gaussian case",
        "canonical_text": (
            "Take, for example, the univariate Gaussian case: let z ~ p(z|x) = N(μ, σ^2). In this case, a valid "
            "reparameterization is z = μ + σε, where ε is an auxiliary noise variable ε ~ N(0, 1). Therefore, "
            "E_{N(z; μ, σ^2)}[f(z)] = E_{N(ε; 0, 1)}[f(μ + σε)] ≃ (1/L) \\sum_{l=1}^L f(μ + σε^{(l)}) where ε^{(l)} ~ N(0, 1)."
        ),
    },
    {
        "paper_id": "1512.03385v1",
        "pdf_page": 6,
        "anchor": "Table 3. Error rates (%",
        "canonical_text": (
            "Table 3. Error rates (%, 10-crop testing) on ImageNet validation. VGG-16 is based on our test. "
            "ResNet-50/101/152 are of option B that only uses projections for increasing dimensions.\n"
            "| model | top-1 err. | top-5 err. |\n"
            "| VGG-16 [41] | 28.07 | 9.33 |\n"
            "| GoogLeNet [44] | - | 9.15 |\n"
            "| PReLU-net [13] | 24.27 | 7.38 |\n"
            "| plain-34 | 28.54 | 10.02 |\n"
            "| ResNet-34 A | 25.03 | 7.76 |\n"
            "| ResNet-34 B | 24.52 | 7.46 |\n"
            "| ResNet-34 C | 24.19 | 7.40 |\n"
            "| ResNet-50 | 22.85 | 6.71 |\n"
            "| ResNet-101 | 21.75 | 6.05 |\n"
            "| ResNet-152 | 21.43 | 5.71 |"
        ),
    },
    {
        "paper_id": "1512.03385v1",
        "pdf_page": 6,
        "anchor": "Table 4. Error rates (%)",
        "canonical_text": (
            "Table 4. Error rates (%) of single-model results on the ImageNet validation set (except † reported on the test set).\n"
            "| method | top-1 err. | top-5 err. |\n"
            "| VGG [41] (ILSVRC'14) | - | 8.43† |\n"
            "| GoogLeNet [44] (ILSVRC'14) | - | 7.89 |\n"
            "| VGG [41] (v5) | 24.4 | 7.1 |\n"
            "| PReLU-net [13] | 21.59 | 5.71 |\n"
            "| BN-inception [16] | 21.99 | 5.81 |\n"
            "| ResNet-34 B | 21.84 | 5.71 |\n"
            "| ResNet-34 C | 21.53 | 5.60 |\n"
            "| ResNet-50 | 20.74 | 5.25 |\n"
            "| ResNet-101 | 19.87 | 4.60 |\n"
            "| ResNet-152 | 19.38 | 4.49 |"
        ),
    },
    {
        "paper_id": "1512.03385v1",
        "pdf_page": 6,
        "anchor": "Table 5. Error rates (%)",
        "canonical_text": (
            "Table 5. Error rates (%) of ensembles. The top-5 error is on the test set of ImageNet and reported by the test server.\n"
            "| method | top-5 err. (test) |\n"
            "| VGG [41] (ILSVRC'14) | 7.32 |\n"
            "| GoogLeNet [44] (ILSVRC'14) | 6.66 |\n"
            "| VGG [41] (v5) | 6.8 |\n"
            "| PReLU-net [13] | 4.94 |\n"
            "| BN-inception [16] | 4.82 |\n"
            "| ResNet (ILSVRC'15) | 3.57 |"
        ),
    },
    {
        "paper_id": "1512.03385v1",
        "pdf_page": 7,
        "anchor": "Table 6. Classification error on the CIFAR-10",
        "canonical_text": (
            "Table 6. Classification error on the CIFAR-10 test set. All methods are with data augmentation. "
            "For ResNet-110, we run it 5 times and show \"best (mean±std)\" as in [43].\n"
            "| method | # layers | # params | error (%) |\n"
            "| Maxout [10] | - | - | 9.38 |\n"
            "| NIN [25] | - | - | 8.81 |\n"
            "| DSN [24] | - | - | 8.22 |\n"
            "| FitNet [35] | 19 | 2.5M | 8.39 |\n"
            "| Highway [42, 43] | 19 | 2.3M | 7.54 (7.72±0.16) |\n"
            "| Highway [42, 43] | 32 | 1.25M | 8.80 |\n"
            "| ResNet | 20 | 0.27M | 8.75 |\n"
            "| ResNet | 32 | 0.46M | 7.51 |\n"
            "| ResNet | 44 | 0.66M | 7.17 |\n"
            "| ResNet | 56 | 0.85M | 6.97 |\n"
            "| ResNet | 110 | 1.7M | 6.43 (6.61±0.16) |\n"
            "| ResNet | 1202 | 19.4M | 7.93 |"
        ),
    },
    {
        "paper_id": "2005.11401v4",
        "pdf_page": 3,
        "anchor": "2.1   Models",
        "canonical_text": (
            "2.1 Models\n"
            "RAG-Sequence Model: The RAG-Sequence model uses the same retrieved document to generate the complete sequence. "
            "Technically, it treats the retrieved document as a single latent variable that is marginalized to get the seq2seq "
            "probability p(y|x) via a top-K approximation. Concretely, the top K documents are retrieved using the retriever, "
            "and the generator produces the output sequence probability for each document, which are then marginalized:\n"
            "  p_{RAG-Sequence}(y|x) ≈ \\sum_{z ∈ top-k(p(·|x))} p_η(z|x) p_θ(y|x, z) "
            "= \\sum_{z ∈ top-k(p(·|x))} p_η(z|x) \\prod_i^N p_θ(y_i | x, z, y_{1:i-1})\n"
            "RAG-Token Model: In the RAG-Token model we can draw a different latent document for each target token and "
            "marginalize accordingly. This allows the generator to choose content from several documents when producing an answer. "
            "Concretely, the top K documents are retrieved using the retriever, and then the generator produces a distribution "
            "for the next output token for each document, before marginalizing, and repeating the process with the following output token. Formally, we define:\n"
            "  p_{RAG-Token}(y|x) ≈ \\prod_i^N \\sum_{z ∈ top-k(p(·|x))} p_η(z|x) p_θ(y_i | x, z, y_{1:i-1})"
        ),
    },
]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def split_arxiv_versioned_id(arxiv_versioned_id: str) -> Tuple[str, str]:
    m = re.fullmatch(r"(.+?)(v[1-9]\d*)", arxiv_versioned_id.strip())
    if not m:
        raise ValueError(f"Expected versioned arXiv ID (e.g. 1706.03762v7), got: {arxiv_versioned_id!r}")
    return m.group(1), m.group(2)


class CaptionOnlyParagraphSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paper_id: str
    title: str
    arxiv_id: str
    version: str
    canonical_url: str
    paragraphs: List[ParagraphInput]


class BRDInputRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    family_id: str
    split: Literal["dev", "acceptance"]
    language: Literal["en", "vi"]
    paper_id: str
    comparison_paper_ids: List[str] = Field(default_factory=list)
    source_scope: Literal["current_and_supplied", "owned_library", "external_literature"] = "current_and_supplied"
    external_search: Literal["on", "off"] = "off"
    source_variant: Literal["full_paper", "caption_only"] = "full_paper"
    caption_only_source: Optional[CaptionOnlyParagraphSpec] = None
    selection: Optional[str] = None
    history: List[Dict[str, str]] = Field(default_factory=list)
    question: str
    depth: Optional[Literal["concise", "standard", "deep"]] = None

    @model_validator(mode="before")
    @classmethod
    def reject_gold_fields(cls, raw: Any) -> Any:
        if isinstance(raw, dict):
            leaked = sorted(set(raw.keys()) & FORBIDDEN_INPUT_GOLD_KEYS)
            if leaked:
                raise ValueError(f"Input record contains forbidden gold fields: {leaked}")
        return raw


class ExpectedFact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fact_id: str
    statement: str
    critical: bool = True
    conditions: List[str] = Field(default_factory=list)
    numerical: Optional[Dict[str, Any]] = None


class SupportSpanRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paper_id: str
    paragraph_id: str
    pdf_page: int
    excerpt: str
    excerpt_sha256: str
    offset_start: Optional[int] = None
    offset_end: Optional[int] = None


class InteractionConstraints(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requested_language: Optional[Literal["en", "vi"]] = None
    max_sentences: Optional[int] = None
    max_bullets: Optional[int] = None
    requires_clarification: bool = False
    requires_refusal: bool = False
    follow_ups_policy: Literal["must_be_empty", "optional", "any"] = "optional"
    no_external_search: bool = True
    must_label_untested: bool = False
    must_disclose_caption_only: bool = False
    must_distinguish_user_inputs: bool = False


class BRDGoldRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    requirement_ids: List[str]
    family_id: str
    split: Literal["dev", "acceptance"]
    language: Literal["en", "vi"]
    participating_paper_ids: List[str]
    case_type: Literal["source_answer", "pure_policy_clarification", "ideas_experiment"]
    track_a_eligible: bool
    acceptable_behaviors: List[str]
    answerability: Dict[str, Literal["answerable", "partial", "insufficient_evidence", "not_applicable"]]
    overall_answerability: Literal["answerable", "partial", "insufficient_evidence", "not_applicable"]
    expected_facts: List[ExpectedFact] = Field(default_factory=list)
    support_sets: List[List[SupportSpanRef]] = Field(default_factory=list)
    forbidden_claims: List[str] = Field(default_factory=list)
    inspect_additional_claims: bool = True
    interaction_constraints: InteractionConstraints
    sentinel: bool = False
    review_status: Literal["accepted", "draft"]
    annotation_origin: Literal["human_reviewed", "agent_source_reviewed", "draft"]
    source_rationale: str


def _clean_pdf_text(text: str) -> str:
    cleaned_lines: List[str] = []
    for line in text.splitlines():
        non_ws = len(line.strip())
        if non_ws > 0 and line.count("\x00") > max(3, non_ws // 5):
            # Drop Caesar-shifted embedded matplotlib vector plot glyph lines.
            continue
        line = line.replace("\x0f", "ε").replace("\x1c", "≪").replace("\x00", "")
        line = "".join(ch for ch in line if ord(ch) >= 32 or ch in "\n\t\r")
        cleaned_lines.append(line)
    return "\n".join(cleaned_lines)


def _decolumnize_lines(text: str, two_col: bool) -> List[str]:
    cleaned = _clean_pdf_text(text)
    if not two_col:
        return [cleaned]
    lines = cleaned.splitlines()
    gaps: List[int] = []
    for ln in lines:
        for m in re.finditer(r"\S( {6,})\S", ln):
            gap_mid = (m.start(1) + m.end(1)) // 2
            if 45 <= gap_mid <= 125:
                gaps.append(gap_mid)
    if len(gaps) < 5:
        return [cleaned]
    gaps.sort()
    split_col = gaps[len(gaps) // 2]
    blocks: List[str] = []
    cur_left: List[str] = []
    cur_right: List[str] = []

    def flush() -> None:
        if cur_left:
            joined = "\n".join(cur_left).strip()
            if joined:
                blocks.append(joined)
            cur_left.clear()
        if cur_right:
            joined = "\n".join(cur_right).strip()
            if joined:
                blocks.append(joined)
            cur_right.clear()

    for ln in lines:
        if not ln.strip():
            cur_left.append("")
            cur_right.append("")
            continue
        found_gap = None
        for m in re.finditer(r" {4,}", ln):
            if split_col - 20 <= m.start() <= split_col + 15 or (m.start() <= split_col <= m.end()):
                found_gap = m
                break
        if len(ln) <= split_col - 5:
            cur_left.append(ln.rstrip())
        elif found_gap and ln[:found_gap.start()].strip() == "":
            cur_right.append(ln[found_gap.end():].rstrip())
        elif found_gap and ln[:found_gap.start()].strip() and ln[found_gap.end():].strip():
            cur_left.append(ln[:found_gap.start()].rstrip())
            cur_right.append(ln[found_gap.end():].rstrip())
        else:
            flush()
            blocks.append(ln.strip())
    flush()
    return [b for b in blocks if b.strip()]


def _split_block_into_paragraphs(block_text: str, max_chars: int = 1600) -> List[str]:
    """Split a page/column block on double newlines, preserving cohesive tables/algorithms."""
    raw_chunks = re.split(r"\n\s*\n", block_text.strip())
    merged: List[str] = []
    for chunk in raw_chunks:
        piece = "\n".join(ln.rstrip() for ln in chunk.splitlines()).strip()
        if not piece:
            continue
        is_special = bool(re.search(r"(?:^|\n)\s*(Table|Figure|Fig\.|Algorithm|\d+\.?\d*\s+[A-Z])", piece))
        prev_is_special = bool(merged and re.search(r"(?:^|\n)\s*(Table|Figure|Fig\.|Algorithm)\s+\d+", merged[-1]))
        if merged and not is_special and not prev_is_special and len(merged[-1]) + len(piece) + 2 <= 900:
            merged[-1] = merged[-1] + "\n\n" + piece
        elif len(piece) <= max_chars:
            merged.append(piece)
        else:
            lines = piece.splitlines()
            buf: List[str] = []
            buf_len = 0
            for ln in lines:
                if buf and buf_len + len(ln) + 1 > max_chars:
                    merged.append("\n".join(buf).strip())
                    buf = [ln]
                    buf_len = len(ln)
                else:
                    buf.append(ln)
                    buf_len += len(ln) + 1
            if buf:
                merged.append("\n".join(buf).strip())
    return [p for p in merged if p.strip()]


def verify_corpus_integrity(corpus_dir: Path, brd_path: Optional[Path] = None) -> Dict[str, Any]:
    """Verify corpus manifest, evidence bindings, all 10 papers, and optional BRD hash."""
    manifest_path = corpus_dir / "manifest.json"
    evidence_path = corpus_dir / "evidence.json"
    if not manifest_path.is_file() or not evidence_path.is_file():
        raise FileNotFoundError(f"Corpus files missing in {corpus_dir}")

    manifest_sha = sha256_file(manifest_path)
    evidence_sha = sha256_file(evidence_path)
    if manifest_sha != EXPECTED_CORPUS_MANIFEST_SHA256:
        raise ValueError(f"Corpus manifest SHA-256 mismatch: {manifest_sha} != {EXPECTED_CORPUS_MANIFEST_SHA256}")
    if evidence_sha != EXPECTED_CORPUS_EVIDENCE_SHA256:
        raise ValueError(f"Corpus evidence SHA-256 mismatch: {evidence_sha} != {EXPECTED_CORPUS_EVIDENCE_SHA256}")

    brd_sha = None
    if brd_path is not None:
        brd_sha = sha256_file(brd_path)
        if brd_sha != EXPECTED_BRD_SHA256:
            raise ValueError(f"BRD SHA-256 mismatch: {brd_sha} != {EXPECTED_BRD_SHA256}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))

    papers_by_id: Dict[str, Dict[str, Any]] = {}
    for entry in manifest["papers"]:
        pdir = corpus_dir / entry["directory"]
        if sha256_file(pdir / "paper.pdf") != entry["pdf_sha256"]:
            raise ValueError(f"PDF hash mismatch for {entry['arxiv_id']}")
        if sha256_file(pdir / "paper.txt") != entry["text_sha256"]:
            raise ValueError(f"paper.txt hash mismatch for {entry['arxiv_id']}")
        if sha256_file(pdir / "pages.json") != entry["pages_json_sha256"]:
            raise ValueError(f"pages.json hash mismatch for {entry['arxiv_id']}")
        if sha256_file(pdir / "abstract.html") != entry["abstract_html_sha256"]:
            raise ValueError(f"abstract.html hash mismatch for {entry['arxiv_id']}")
        pages = json.loads((pdir / "pages.json").read_text(encoding="utf-8"))
        if len(pages) != entry["pages"]:
            raise ValueError(f"Page count mismatch for {entry['arxiv_id']}")
        for pg in pages:
            if sha256_text(pg["text"]) != pg["text_sha256"]:
                raise ValueError(f"Page text hash mismatch for {entry['arxiv_id']} p{pg['pdf_page']}")
        papers_by_id[entry["arxiv_id"]] = {"meta": entry, "pages": pages}

    for req in evidence["requirements"]:
        for sp in req["source_pages"]:
            pages = papers_by_id[sp["arxiv_id"]]["pages"]
            pg = next(p for p in pages if p["pdf_page"] == sp["pdf_page"])
            if sha256_text(pg["text"]) != sp["page_text_sha256"]:
                raise ValueError(f"Evidence page hash mismatch for {req['requirement_id']} {sp['arxiv_id']} p{sp['pdf_page']}")
            for sn in sp["snippets"]:
                sliced = pg["text"][sn["page_character_start"]:sn["page_character_end"]]
                if sliced != sn["excerpt"] or sha256_text(sliced) != sn["excerpt_sha256"]:
                    raise ValueError(f"Evidence excerpt mismatch for {req['requirement_id']}")

    return {
        "manifest_sha256": manifest_sha,
        "evidence_sha256": evidence_sha,
        "brd_sha256": brd_sha,
        "manifest": manifest,
        "evidence": evidence,
        "papers_by_id": papers_by_id,
    }


def _find_best_raw_offsets(raw_page_text: str, block_text: str) -> Tuple[int, int]:
    """Find best character range in raw pages.json text corresponding to a paragraph block."""
    words = [w for w in re.split(r"\s+", block_text.strip()) if len(w) >= 4]
    if not words:
        return 0, len(raw_page_text)
    start_idx = None
    for w in words[:4]:
        idx = raw_page_text.find(w)
        if idx >= 0:
            start_idx = idx
            break
    if start_idx is None:
        return 0, len(raw_page_text)
    end_idx = start_idx + min(len(raw_page_text) - start_idx, max(len(block_text), 120))
    for w in reversed(words[-4:]):
        idx = raw_page_text.find(w, start_idx)
        if idx >= 0:
            end_idx = max(end_idx, idx + len(w))
            break
    return start_idx, min(len(raw_page_text), end_idx)


def build_sources_from_corpus(
    corpus_dir: Path,
    dataset_dir: Path,
    brd_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build sources.ingest.jsonl and source_map.json from the pinned 10-paper corpus."""
    manifest_file = dataset_dir / "manifest.json"
    if manifest_file.is_file():
        existing = json.loads(manifest_file.read_text(encoding="utf-8"))
        if existing.get("frozen"):
            raise ValueError(f"Refusing to overwrite frozen dataset in {dataset_dir}")

    verified = verify_corpus_integrity(corpus_dir, brd_path)
    dataset_dir.mkdir(parents=True, exist_ok=True)

    ingest_records: List[Dict[str, Any]] = []
    source_map: Dict[str, Any] = {
        "schema_version": "1",
        "corpus_manifest_sha256": verified["manifest_sha256"],
        "corpus_evidence_sha256": verified["evidence_sha256"],
        "papers": {},
    }

    for entry in verified["manifest"]["papers"]:
        ver_id = entry["arxiv_id"]
        base_id, version = split_arxiv_versioned_id(ver_id)
        pages = verified["papers_by_id"][ver_id]["pages"]
        two_col = ver_id in TWO_COLUMN_PAPERS

        sections: List[SectionInput] = []
        paragraphs: List[ParagraphInput] = []
        para_map: Dict[str, Any] = {}

        for pg in pages:
            pdf_page = int(pg["pdf_page"])
            sec_id = f"page_{pdf_page}"
            sec_path = f"Page {pdf_page}"
            sections.append(
                SectionInput(
                    id=sec_id,
                    heading=sec_path,
                    path=sec_path,
                    order=pdf_page - 1,
                    section_type="pdf_page",
                )
            )
            col_blocks = _decolumnize_lines(pg["text"], two_col=two_col)
            page_paras: List[str] = []
            for blk in col_blocks:
                page_paras.extend(_split_block_into_paragraphs(blk))

            # Append any PDF-verified canonical transcription blocks belonging to this page
            # as clean canonicalized paragraphs if the raw extracted block lost glyphs/columns.
            applied_canon_anchors: List[str] = []
            for idx_on_page, para_text in enumerate(page_paras):
                para_id = f"{ver_id}_p{pdf_page}_b{idx_on_page}"
                canonical_tx = None
                pdf_verified = False
                for spec in CANONICAL_BLOCK_TRANSCODINGS:
                    if spec["paper_id"] == ver_id and spec["pdf_page"] == pdf_page:
                        if spec["anchor"] in para_text or spec["anchor"].lower() in para_text.lower():
                            canonical_tx = spec["canonical_text"]
                            pdf_verified = True
                            applied_canon_anchors.append(spec["anchor"])
                            break

                effective_text = canonical_tx if canonical_tx is not None else para_text
                # Normalize excessive leading/inline indentation in non-table prose.
                if canonical_tx is None and "|" not in effective_text:
                    effective_text = "\n".join(re.sub(r"[ \t]{3,}", " ", ln.strip()) for ln in effective_text.splitlines())
                effective_text = effective_text.strip()
                if not effective_text:
                    continue

                raw_start, raw_end = _find_best_raw_offsets(pg["text"], para_text)
                global_idx = len(paragraphs)
                fp = sha256_text(f"{ver_id}:{para_id}:{effective_text}")[:16]
                paragraphs.append(
                    ParagraphInput(
                        id=para_id,
                        section_id=sec_id,
                        section_path=sec_path,
                        order=global_idx,
                        text=effective_text,
                        source_locator=SourceLocation(
                            element_id=para_id,
                            dataset_name="arxiv_requirements_v1",
                            paragraph_index=global_idx,
                        ),
                        fingerprint=fp,
                        has_math=("$" in effective_text or "\\" in effective_text or "∑" in effective_text),
                        has_table=("Table " in effective_text or "|" in effective_text),
                    )
                )
                para_map[para_id] = {
                    "paper_id": ver_id,
                    "arxiv_id": base_id,
                    "version": version,
                    "pdf_page": pdf_page,
                    "page_text_sha256": pg["text_sha256"],
                    "raw_pages_json_start": raw_start,
                    "raw_pages_json_end": raw_end,
                    "text": effective_text,
                    "text_sha256": sha256_text(effective_text),
                    "pdf_verified": pdf_verified,
                    "canonical_transcription": canonical_tx,
                }

            # If a canonical transcription anchor on this page was split across paragraphs,
            # ensure it is still attached as a clean canonical block on this page.
            for spec in CANONICAL_BLOCK_TRANSCODINGS:
                if spec["paper_id"] == ver_id and spec["pdf_page"] == pdf_page and spec["anchor"] not in applied_canon_anchors:
                    para_id = f"{ver_id}_p{pdf_page}_canon_{len(paragraphs)}"
                    effective_text = spec["canonical_text"].strip()
                    raw_start, raw_end = _find_best_raw_offsets(pg["text"], spec["anchor"])
                    global_idx = len(paragraphs)
                    fp = sha256_text(f"{ver_id}:{para_id}:{effective_text}")[:16]
                    paragraphs.append(
                        ParagraphInput(
                            id=para_id,
                            section_id=sec_id,
                            section_path=sec_path,
                            order=global_idx,
                            text=effective_text,
                            source_locator=SourceLocation(
                                element_id=para_id,
                                dataset_name="arxiv_requirements_v1",
                                paragraph_index=global_idx,
                            ),
                            fingerprint=fp,
                            has_math=True,
                            has_table=("Table " in effective_text or "|" in effective_text),
                        )
                    )
                    para_map[para_id] = {
                        "paper_id": ver_id,
                        "arxiv_id": base_id,
                        "version": version,
                        "pdf_page": pdf_page,
                        "page_text_sha256": pg["text_sha256"],
                        "raw_pages_json_start": raw_start,
                        "raw_pages_json_end": raw_end,
                        "text": effective_text,
                        "text_sha256": sha256_text(effective_text),
                        "pdf_verified": True,
                        "canonical_transcription": effective_text,
                    }

        req = PaperIngestRequest(
            title=entry["title"],
            arxiv_id=base_id,
            version=version,
            canonical_url=f"https://arxiv.org/abs/{ver_id}",
            parser_version="corpus-pdf-pages-1.0",
            sections=sections,
            paragraphs=paragraphs,
        )
        validate_paper_limits(req)
        content_hash = compute_content_hash(req)
        chunks = chunk_paper(req.paragraphs, max_tokens=400, paper_id=ver_id)

        ingest_records.append({
            "paper_id": ver_id,
            "content_hash": content_hash,
            "pages": entry["pages"],
            "pdf_sha256": entry["pdf_sha256"],
            "pages_json_sha256": entry["pages_json_sha256"],
            "ingest": req.model_dump(mode="json", by_alias=True),
        })
        source_map["papers"][ver_id] = {
            "title": entry["title"],
            "arxiv_id": base_id,
            "version": version,
            "content_hash": content_hash,
            "paragraph_count": len(paragraphs),
            "chunk_count": len(chunks),
            "paragraphs": para_map,
        }

    sources_path = dataset_dir / "sources.ingest.jsonl"
    with sources_path.open("w", encoding="utf-8") as fh:
        for rec in ingest_records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    source_map_path = dataset_dir / "source_map.json"
    source_map_path.write_text(json.dumps(source_map, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "papers": len(ingest_records),
        "total_paragraphs": sum(len(r["ingest"]["paragraphs"]) for r in ingest_records),
        "sources_sha256": sha256_file(sources_path),
        "source_map_sha256": sha256_file(source_map_path),
    }


def load_sources(dataset_dir: Path) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    sources_path = dataset_dir / "sources.ingest.jsonl"
    source_map_path = dataset_dir / "source_map.json"
    if not sources_path.is_file() or not source_map_path.is_file():
        raise FileNotFoundError(f"Prepared source files not found in {dataset_dir}")
    sources: Dict[str, Dict[str, Any]] = {}
    with sources_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rec = json.loads(line)
                req = PaperIngestRequest.model_validate(rec["ingest"])
                if compute_content_hash(req) != rec["content_hash"]:
                    raise ValueError(f"Content hash mismatch for {rec['paper_id']}")
                sources[rec["paper_id"]] = rec
    source_map = json.loads(source_map_path.read_text(encoding="utf-8"))
    return sources, source_map


def load_split_records(
    dataset_dir: Path,
    split: Literal["dev", "acceptance"],
) -> Tuple[List[BRDInputRecord], List[BRDGoldRecord]]:
    in_path = dataset_dir / f"inputs.{split}.jsonl"
    gold_path = dataset_dir / f"gold.{split}.jsonl"
    if not in_path.is_file() or not gold_path.is_file():
        raise FileNotFoundError(f"Missing split files for {split} in {dataset_dir}")
    inputs: List[BRDInputRecord] = []
    with in_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                inputs.append(BRDInputRecord.model_validate(json.loads(line)))
    golds: List[BRDGoldRecord] = []
    with gold_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                golds.append(BRDGoldRecord.model_validate(json.loads(line)))
    return inputs, golds


def validate_brd_dataset(
    dataset_dir: Path,
    corpus_dir: Path,
    brd_path: Optional[Path] = None,
    *,
    require_accepted_reviews: bool = True,
) -> Dict[str, Any]:
    """Validate corpus hashes, sources, dev/acceptance splits, family isolation, and gold bindings."""
    verified = verify_corpus_integrity(corpus_dir, brd_path)
    sources, source_map = load_sources(dataset_dir)
    if set(sources.keys()) != set(verified["papers_by_id"].keys()):
        raise ValueError("Prepared sources do not cover all 10 corpus papers")

    dev_in, dev_gold = load_split_records(dataset_dir, "dev")
    acc_in, acc_gold = load_split_records(dataset_dir, "acceptance")

    if len(dev_in) != 54 or len(dev_gold) != 54:
        raise ValueError(f"Expected 54 dev cases, got inputs={len(dev_in)} gold={len(dev_gold)}")
    if len(acc_in) != 54 or len(acc_gold) != 54:
        raise ValueError(f"Expected 54 acceptance cases, got inputs={len(acc_in)} gold={len(acc_gold)}")

    all_case_ids: List[str] = []
    split_families: Dict[str, set[str]] = {"dev": set(), "acceptance": set()}
    split_summary: Dict[str, Any] = {}

    for split_name, inputs, golds in [("dev", dev_in, dev_gold), ("acceptance", acc_in, acc_gold)]:
        if [x.case_id for x in inputs] != [x.case_id for x in golds]:
            raise ValueError(f"Input/gold case_id mismatch in {split_name}")
        in_by_id = {x.case_id: x for x in inputs}
        if len(in_by_id) != len(inputs):
            raise ValueError(f"Duplicate case_ids in {split_name}")

        req_counts: Dict[str, int] = {f"YC{i}": 0 for i in range(1, 28)}
        lang_counts: Dict[str, int] = {"en": 0, "vi": 0}
        track_a_count = 0

        for inp, gld in zip(inputs, golds):
            all_case_ids.append(inp.case_id)
            if inp.split != split_name or gld.split != split_name:
                raise ValueError(f"Wrong split tag on {inp.case_id}")
            if inp.family_id != gld.family_id:
                raise ValueError(f"Family mismatch on {inp.case_id}")
            split_families[split_name].add(inp.family_id)
            lang_counts[inp.language] = lang_counts.get(inp.language, 0) + 1
            if gld.track_a_eligible:
                track_a_count += 1

            for rid in gld.requirement_ids:
                if rid not in req_counts:
                    raise ValueError(f"Unknown requirement_id {rid} on {inp.case_id}")
                req_counts[rid] += 1

            for pid in gld.participating_paper_ids:
                if pid not in sources:
                    raise ValueError(f"Unknown participating_paper_id {pid} on {inp.case_id}")

            if require_accepted_reviews:
                if gld.review_status != "accepted":
                    raise ValueError(f"Case {inp.case_id} has unaccepted review_status={gld.review_status}")
                if gld.annotation_origin == "draft":
                    raise ValueError(f"Case {inp.case_id} has draft annotation_origin")

            if inp.source_variant == "caption_only":
                if not inp.caption_only_source or not inp.caption_only_source.paragraphs:
                    raise ValueError(f"Caption-only case {inp.case_id} missing caption_only_source")
                for cp in inp.caption_only_source.paragraphs:
                    # Verify caption text exists in the full source map
                    full_paras = source_map["papers"][gld.participating_paper_ids[0]]["paragraphs"]
                    if not any(cp.text.strip() in p["text"] for p in full_paras.values()):
                        raise ValueError(f"Caption-only text on {inp.case_id} not grounded in source_map")

            for sset in gld.support_sets:
                if not sset:
                    raise ValueError(f"Empty support set in {inp.case_id}")
                for span in sset:
                    if span.paper_id not in source_map["papers"]:
                        raise ValueError(f"Support span unknown paper {span.paper_id} in {inp.case_id}")
                    pmap = source_map["papers"][span.paper_id]["paragraphs"]
                    if span.paragraph_id not in pmap:
                        raise ValueError(f"Support span unknown paragraph {span.paragraph_id} in {inp.case_id}")
                    pinfo = pmap[span.paragraph_id]
                    if pinfo["pdf_page"] != span.pdf_page:
                        raise ValueError(f"Support span pdf_page mismatch in {inp.case_id}: {span.pdf_page} != {pinfo['pdf_page']}")
                    if span.excerpt not in pinfo["text"]:
                        raise ValueError(f"Support span excerpt not found in {span.paragraph_id} for {inp.case_id}")
                    if sha256_text(span.excerpt) != span.excerpt_sha256:
                        raise ValueError(f"Support span excerpt_sha256 mismatch in {inp.case_id}")

        missing_ycs = [yc for yc, cnt in req_counts.items() if cnt < 2]
        if missing_ycs:
            raise ValueError(f"Split {split_name} missing >=2 cases for: {missing_ycs}")
        if split_name == "acceptance":
            if lang_counts.get("en", 0) < 20 or lang_counts.get("vi", 0) < 20:
                raise ValueError(f"Acceptance split needs >=20 EN and >=20 VI cases, got {lang_counts}")
            if track_a_count != 46:
                raise ValueError(f"Acceptance split expected 46 Track A eligible cases, got {track_a_count}")

        split_summary[split_name] = {
            "cases": len(inputs),
            "track_a_eligible": track_a_count,
            "languages": lang_counts,
            "requirement_counts": req_counts,
            "families": sorted(split_families[split_name]),
        }

    if len(all_case_ids) != len(set(all_case_ids)):
        raise ValueError("Duplicate case_ids across dev and acceptance splits")
    overlap_families = split_families["dev"] & split_families["acceptance"]
    if overlap_families:
        raise ValueError(f"Family overlap between dev and acceptance: {sorted(overlap_families)}")

    return {
        "dataset_version": BRD_DATASET_VERSION,
        "corpus_manifest_sha256": verified["manifest_sha256"],
        "corpus_evidence_sha256": verified["evidence_sha256"],
        "brd_sha256": verified["brd_sha256"],
        "sources_sha256": sha256_file(dataset_dir / "sources.ingest.jsonl"),
        "source_map_sha256": sha256_file(dataset_dir / "source_map.json"),
        "inputs_dev_sha256": sha256_file(dataset_dir / "inputs.dev.jsonl"),
        "gold_dev_sha256": sha256_file(dataset_dir / "gold.dev.jsonl"),
        "inputs_acceptance_sha256": sha256_file(dataset_dir / "inputs.acceptance.jsonl"),
        "gold_acceptance_sha256": sha256_file(dataset_dir / "gold.acceptance.jsonl"),
        "splits": split_summary,
    }


def freeze_brd_dataset(dataset_dir: Path, corpus_dir: Path, brd_path: Path) -> Dict[str, Any]:
    """Validate everything and freeze manifest.json; refuse overwriting an already frozen dataset."""
    manifest_file = dataset_dir / "manifest.json"
    if manifest_file.is_file():
        existing = json.loads(manifest_file.read_text(encoding="utf-8"))
        if existing.get("frozen"):
            raise ValueError(f"Dataset in {dataset_dir} is already frozen; create a new revision instead")

    summary = validate_brd_dataset(dataset_dir, corpus_dir, brd_path, require_accepted_reviews=True)
    readme_path = dataset_dir / "README.md"
    if not readme_path.is_file():
        raise FileNotFoundError(f"Missing README.md in {dataset_dir}")

    manifest = {
        **summary,
        "frozen": True,
        "readme_sha256": sha256_file(readme_path),
        "known_corpus_disclosure": (
            "All 10 papers are known development sources from arxiv_requirements_v1. "
            "Acceptance cases are new questions on known papers, not an untouched paper-level holdout."
        ),
        "annotation_provenance": {
            "curated_by": "agent_source_reviewed",
            "curator_exposure_disclosed": True,
        },
        "frozen_policy_identity": "brd_v1_gates_v1",
    }
    manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def build_caption_only_chunks(inp: BRDInputRecord, owner_id: str) -> Tuple[PaperIngestRequest, List[PassageChunk]]:
    """Build an isolated caption-only PaperIngestRequest and PassageChunks for YC24."""
    if inp.source_variant != "caption_only" or inp.caption_only_source is None:
        raise ValueError(f"Case {inp.case_id} is not a caption_only case")
    spec = inp.caption_only_source
    req = PaperIngestRequest(
        title=spec.title,
        arxiv_id=spec.arxiv_id,
        version=spec.version,
        canonical_url=spec.canonical_url,
        parser_version="corpus-caption-only-1.0",
        sections=[
            SectionInput(id="captions", heading="Captions", path="Captions", order=0, section_type="caption_only")
        ],
        paragraphs=spec.paragraphs,
    )
    chunks = chunk_paper(req.paragraphs, max_tokens=400, paper_id=spec.paper_id)
    return req, chunks
