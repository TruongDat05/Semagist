"""Define data contracts for agent execution and HTTP endpoints.

Define actions, observations, answer blocks with text and evidence_ids,
run states, and HTTP responses. Use shared message and observation
formats across both model aliases.

Record per-attempt metadata, finish reasons, errors, and stop reasons so
the controller, router, and evaluator interpret outcomes consistently.
"""

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator
from typing import Literal, Annotated
from backend.app.core.config import CHAT_TOKEN_LIMIT
from backend.app.core.schemas import EvidenceItem


class ImageInput(BaseModel):
    name: str = Field(default="Research image", max_length=200)
    data_url: str = Field(max_length=700000)

    @model_validator(mode="after")
    def validate_image(self):
        import base64
        import re
        match = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)", self.data_url)
        if not match:
            raise ValueError("Only inline PNG, JPEG and WebP images are supported")
        try:
            data = base64.b64decode(match[2], validate=True)
        except ValueError as err:
            raise ValueError("Invalid image encoding") from err
        signatures = {"png": data.startswith(b"\x89PNG\r\n\x1a\n"), "jpeg": data.startswith(b"\xff\xd8\xff"),
                      "webp": data.startswith(b"RIFF") and data[8:12] == b"WEBP"}
        if not data or len(data) > 512 * 1024 or not signatures[match[1]]:
            raise ValueError("Invalid image or image exceeds 512 KiB")
        return self


def multimodal_content(text, images):
    if not images:
        return text
    return [{"type": "text", "text": text}] + [
        {"type": "image_url", "image_url": {"url": image.data_url}} for image in images
    ]


class RunState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    EVIDENCE_ONLY = "evidence_only"
    CANCELLED = "cancelled"
    FAILED = "failed"
    REFUSED = "refused"
    NEEDS_CLARIFICATION = "needs_clarification"


class AnswerBlock(BaseModel):
    text: str
    evidence_ids: List[str] = Field(default_factory=list)
    kind: Literal["finding", "derivation", "proposal"] = "finding"


class MemoryCandidate(BaseModel):
    kind: Literal['user_context', 'paper_knowledge']
    quote: str = Field(min_length=12, max_length=600)
    evidence_id: str = Field(default='', max_length=160)


class ResearchMemoryUpdate(BaseModel):
    """An exact user quotation plus retrieval hints, never a generated user fact."""
    quote: str = Field(min_length=12, max_length=600)
    topic: str = Field(default='', max_length=80)
    tags: List[str] = Field(default_factory=list, max_length=6)
    replaces_id: str = Field(default='', max_length=64)
    active: bool = True


class StepProgress(BaseModel):
    step_index: int
    action_name: str
    message: str
    phase: Optional[Literal['started', 'completed', 'failed']] = None
    operation_id: Optional[str] = None
    event_type: Literal['activity', 'acknowledgment', 'reasoning_summary', 'evidence_verification', 'answer_streaming', 'completion'] = 'activity'
    started_ms: Optional[int] = None
    elapsed_ms: Optional[int] = None
    duration_ms: Optional[int] = None


MAX_ATTACHED_IMAGES = 5
MAX_ATTACHED_IMAGES_BYTES = 1600 * 1024


class AgentRunRequest(BaseModel):
    request_id: str
    paper_id: str
    question: str
    history: List[Dict[str, Any]] = Field(default_factory=list)
    mode: Literal["A1", "A2"] = "A2"
    level: Literal["low", "medium", "high"] = "low"
    chat_id: Optional[str] = Field(default=None, max_length=100)
    images: List[ImageInput] = Field(default_factory=list, max_length=MAX_ATTACHED_IMAGES)
    research_mode: Literal['ask_paper', 'explain', 'literature_review', 'compare', 'deep_research', 'ideas', 'experiments'] = 'ask_paper'
    response_depth: Literal['concise', 'standard', 'deep'] = 'standard'
    external_search: Literal['auto', 'on', 'off'] = 'auto'
    deep_research: bool = False
    comparison_paper_ids: List[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def validate_request(self):
        from backend.app.core.config import get_settings
        limits = get_settings().limits
        # 512 KiB per image, 1600 KiB combined, inside the 3 MiB HTTP body cap.
        import base64
        if sum(len(base64.b64decode(image.data_url.split(',', 1)[1])) for image in self.images) > MAX_ATTACHED_IMAGES_BYTES:
            raise ValueError('Images together exceed 1600 KiB')
        if not self.request_id.strip() or not self.paper_id.strip():
            raise ValueError("request_id and paper_id are required")
        if not self.question.strip() or len(self.question) > limits.max_question_chars:
            raise ValueError("Invalid question length")
        if len(self.history) > limits.max_history_turns * 2:
            raise ValueError("Too much history")
        for turn in self.history:
            if set(turn) != {"role", "content"} or turn["role"] not in ("user", "assistant"):
                raise ValueError("Invalid history role or fields")
            if not isinstance(turn["content"], str) or not turn["content"].strip() or len(turn["content"]) > limits.max_question_chars * 4:
                raise ValueError("Invalid history content")
        return self


class AgentRunResponse(BaseModel):
    run_id: str
    paper_id: str
    status: RunState
    answer_blocks: Optional[List[AnswerBlock]] = None
    evidence: Optional[List[EvidenceItem]] = None
    answering_metadata: Optional["GroundingSummary"] = None
    serving_model: Optional[str] = None
    fallback_reason: Optional[str] = None
    limitations: Optional[str] = None
    retrieval_mode: Optional[str] = None
    retrieval_fallback_reason: Optional[str] = None
    step_progress: Optional[List[StepProgress]] = None
    error_message: Optional[str] = None
    follow_ups: List[str] = Field(default_factory=list)
    chat_id: Optional[str] = None
    tokens_used: int = 0
    token_limit: int = CHAT_TOKEN_LIMIT
    usage_estimated: bool = False
    chat_exhausted: bool = False
    research_mode: str = 'ask_paper'
    response_depth: str = 'standard'
    external_search: str = 'auto'
    deep_research: bool = False
    research_skills: List[str] = Field(default_factory=list)
    research_depth: Optional[Literal['concise', 'standard', 'deep']] = None
    user_feedback: Optional[Literal['like', 'dislike']] = None


class AgentResult(BaseModel):
    run_id: str
    paper_id: str
    status: RunState
    answer_blocks: List[AnswerBlock] = Field(default_factory=list)
    evidence: List[EvidenceItem] = Field(default_factory=list)
    emitted_citation_ids: List[str] = Field(default_factory=list)
    serving_model: str
    answering_metadata: Optional["GroundingSummary"] = None
    verification_trace: Optional["AnsweringTrace"] = None
    retrieval_mode: Optional[str] = None
    retrieval_fallback_reason: Optional[str] = None
    fallback_reason: Optional[str] = None
    error_message: Optional[str] = None
    limitations: Optional[str] = None
    follow_ups: List[str] = Field(default_factory=list)
    memory_candidates: List[MemoryCandidate] = Field(default_factory=list)


# Internal stage contracts. Public request fields above retain their serialization
# defaults so historical request fingerprints continue to match.
from pydantic import ConfigDict
from backend.app.core.schemas import SourceLocation


BoundedId = Annotated[str, Field(min_length=1, max_length=200)]


class StrictRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", revalidate_instances="always")


class EvidenceSpan(StrictRecord):
    span_id: str = Field(max_length=80)
    paper_id: str = Field(max_length=200)
    owner_id: str = Field(max_length=200)
    source_version: str = Field(max_length=200)
    parent_passage_id: str = Field(max_length=200)
    offset_start: int = Field(ge=0)
    offset_end: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=64000)
    text_hash: str = Field(min_length=64, max_length=64)
    locator: SourceLocation
    fingerprint: Optional[str] = None
    section_id: Optional[str] = None
    section_path: str = Field(default="", max_length=2000)
    source_type: Literal['paper', 'external', 'comparison', 'calculation', 'attachment'] = 'paper'
    source_title: Optional[str] = None
    source_url: Optional[str] = None

    @model_validator(mode="after")
    def offsets(self):
        if self.offset_end - self.offset_start != len(self.text):
            raise ValueError("Invalid source offsets")
        return self


class EvidenceView(StrictRecord):
    spans: List[EvidenceSpan] = Field(default_factory=list, max_length=1024)
    context_hash: str = Field(min_length=64, max_length=64)
    parent_ids: List[BoundedId] = Field(default_factory=list, max_length=1024)
    token_estimate: int = Field(ge=0)
    truncated: bool = False


class DraftClaim(StrictRecord):
    claim_id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=4000)
    evidence_ids: List[BoundedId] = Field(default_factory=list, max_length=10)
    kind: Literal["finding", "derivation", "proposal"] = "finding"
    basis_claim_ids: List[BoundedId] = Field(default_factory=list, max_length=8)


class DraftAnswer(StrictRecord):
    claims: List[DraftClaim] = Field(default_factory=list, max_length=16)
    disposition: Literal["answered", "partial", "abstained"] = "answered"
    memory_candidates: List[MemoryCandidate] = Field(default_factory=list, max_length=3)
    follow_ups: List[Annotated[str, Field(min_length=8, max_length=300)]] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def unique_claims(self):
        ids = [c.claim_id for c in self.claims]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate claim IDs")
        findings = {c.claim_id for c in self.claims if c.kind == "finding"}
        for claim in self.claims:
            if claim.kind == "proposal":
                if not claim.basis_claim_ids or not set(claim.basis_claim_ids) <= findings:
                    raise ValueError("A proposal must reference factual premises in this draft")
            elif claim.basis_claim_ids:
                raise ValueError("Only proposals can reference basis claims")
        return self


class EvidenceQuote(StrictRecord):
    passage_id: str = Field(min_length=1, max_length=200)
    span_id: str = Field(min_length=1, max_length=80)
    quote: str = Field(default="", max_length=2000)
    quote_id: Optional[str] = Field(default=None, min_length=1, max_length=80)
    start: Optional[int] = Field(default=None, ge=0)
    end: Optional[int] = Field(default=None, ge=1)

    @model_validator(mode="after")
    def quote_or_selection_required(self):
        if not self.quote and not self.quote_id:
            raise ValueError("A quote needs exact text or a source quote ID")
        return self


class QuestionAspect(StrictRecord):
    aspect_id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=512)


class ClaimAssessment(StrictRecord):
    claim_id: str = Field(min_length=1, max_length=80)
    verdict: Literal["supported", "contradicted", "not_enough_evidence"]
    aspect_ids: List[BoundedId] = Field(default_factory=list, max_length=6)
    quotes: List[EvidenceQuote] = Field(default_factory=list, max_length=8)
    justification: Optional[str] = Field(default="", max_length=800)


class AspectAssessment(QuestionAspect):
    evidence_sufficiency: Literal["sufficient", "insufficient"]
    answer_coverage: Literal["complete", "partial", "missing"]
    claim_ids: List[BoundedId] = Field(default_factory=list, max_length=12)
    quotes: List[EvidenceQuote] = Field(default_factory=list, max_length=8)
    missing_detail: Optional[str] = Field(default="", max_length=512)


class RecoveryQuery(StrictRecord):
    query_id: str = Field(min_length=1, max_length=80)
    query: str = Field(min_length=1, max_length=512)
    target_aspect_ids: List[BoundedId] = Field(default_factory=list, max_length=6)
    target_claim_ids: List[BoundedId] = Field(default_factory=list, max_length=12)


class VerificationReport(StrictRecord):
    schema_version: Literal["1"] = "1"
    draft_hash: str = Field(min_length=64, max_length=64)
    context_hash: str = Field(min_length=64, max_length=64)
    aspects: List[AspectAssessment] = Field(min_length=1, max_length=6)
    claims: List[ClaimAssessment] = Field(default_factory=list, max_length=16)
    recovery_queries: List[RecoveryQuery] = Field(default_factory=list, max_length=4)


class GroundingSummary(StrictRecord):
    schema_version: Literal["1"] = "1"
    method_id: Literal["B0", "B1", "B2", "P1"]
    verification_state: Literal["not_run", "verified", "initial_only", "failed"] = "not_run"
    verification_scope: Optional[Literal["citation_binding", "claim_audit"]] = None
    deep_research: bool = False
    reasoning_active: bool = False
    reasoning_tokens: int = Field(default=0, ge=0)
    answer_outcome: Optional[Literal["answered", "partial", "abstained"]] = None
    stop_reason: Literal["sufficient", "verification_only", "corrected", "recovery_limit", "no_new_evidence", "no_valid_recovery_query", "no_evidence_returned", "budget_limited", "retrieval_error", "generation_error", "verification_error", "cancelled", "context_ineligible"]
    recovery_rounds: int = Field(default=0, ge=0, le=1)
    retrieval_rounds: int = Field(default=0, ge=0, le=2)
    correction_count: int = Field(default=0, ge=0, le=1)
    missing_aspects: List[str] = Field(default_factory=list, max_length=6)


class AnsweringTrace(StrictRecord):
    schema_version: Literal["1"] = "1"
    stages: List[Dict[str, Any]] = Field(default_factory=list, max_length=8)
    retrievals: List[Dict[str, Any]] = Field(default_factory=list, max_length=3)
    evidence_views: List[Dict[str, Any]] = Field(default_factory=list, max_length=3)
    decisions: List[str] = Field(default_factory=list, max_length=8)
    attempts: List[Dict[str, Any]] = Field(default_factory=list, max_length=8)

AgentResult.model_rebuild()
AgentRunResponse.model_rebuild()
