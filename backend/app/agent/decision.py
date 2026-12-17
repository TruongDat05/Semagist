"""Selective agent orchestration using an optional configured decision model."""
from __future__ import annotations

from typing import Literal, Optional, Tuple
import re

from backend.app.agent.scope import (
    ResearchPlan,
    _FAST_ANAPHORA_RE,
    _FAST_LIMITATION_RE,
    _FAST_MEMORY_RE,
    _FAST_SECTION_ANCHOR_RE,
    _FAST_STYLE_FOLLOWUP_RE,
    _NO_FOLLOWUP_RE,
    _OWNED_LIBRARY_RE,
    context_acknowledgment,
    detect_question_language,
    extract_requested_language,
    overview_query,
)

# Explicit external-literature cues (EN + VI) that require LLM scope planning
# to extract clean English `external_targets` and `external_queries` rather than
# sending raw user prose to arXiv/OpenAlex.
_EXPLICIT_EXTERNAL_LIT_RE = re.compile(
    r"\b(?:original (?:papers?|studies)|primary (?:papers?|studies)|bài (?:báo )?gốc|paper gốc|công trình gốc)\b|"
    r"\b(?:external\s+literature|other\s+papers?|recent\s+papers?|literature\s+review|"
    r"prior\s+work|related\s+papers?|follow[- ]up\s+papers?|subsequent\s+works?|"
    r"compare\s+(?:it\s+|this\s+)?with\s+(?:other|newer|recent|external))\b|"
    r"tài\s+liệu\s+(?:bên\s+)?ngoài|tài\s+liệu\s+khác|bài\s+báo\s+khác|paper\s+khác|"
    r"nghiên\s+cứu\s+(?:khác|mở\s+rộng|sau\b)|phương\s+pháp\s+[^,.?]{0,40}\bsau\b|"
    r"đối\s+chiếu\s+thêm\s+với|so\s+sánh\s+thêm\s+với",
    re.I,
)
from backend.app.core.config import get_settings
from backend.app.providers.client import DecisionClient


ORCHESTRATION_QUESTIONS = {
    "is_out_of_scope_or_ambiguous": {
        "type": "noul",
        "instructions": (
            "Should this request be refused (e.g. code writing/execution, non-scientific chat like weather/cooking) "
            "or clarified because it is too vague or depends on unresolved prior chat references? "
            "Answer no for valid research questions about the paper or its figures/ideas."
        ),
    },
    "is_ideation_or_proposal": {
        "type": "noul",
        "instructions": (
            "Is the user asking to brainstorm or propose new research directions, paper extensions, "
            "novel hypotheses, or experimental designs beyond simply explaining the paper?"
        ),
    },
    "needs_external_literature": {
        "type": "noul",
        "instructions": (
            "Does the user explicitly ask to search external literature, find other papers, "
            "or compare this paper against external works not already supplied?"
        ),
    },
    "needs_deep_detail": {
        "type": "noul",
        "instructions": (
            "Does the user explicitly ask for an exhaustive, long, step-by-step derivation, "
            "or thorough deep breakdown rather than a concise or standard answer?"
        ),
    },
    "needs_figure_vision": {
        "type": "noul",
        "instructions": (
            "Does answering this question require visually inspecting a figure, chart, plot, "
            "or diagram in the open paper?"
        ),
    },
}


async def orchestrate_with_decider(
    req,
    title: str,
    paper_excerpt: str,
    *,
    owner_id: str,
    run_id: str,
    attachment_count: int = 0,
    deep_research: bool = False,
    client: Optional[DecisionClient] = None,
) -> Tuple[Optional[ResearchPlan], Optional[dict]]:
    """Use the optional decision model to orchestrate routing before full scope analysis."""
    settings = get_settings()
    if (
        settings.mock_providers
        or not settings.models.decision
        or (client is None and not (settings.decision_api_key and settings.decision_api_url))
        or getattr(req, "comparison_paper_ids", None)
    ):
        return None, None

    clean_q = " ".join((getattr(req, "question", "") or "").split()).strip()
    if not clean_q:
        return None, None

    decider = client or DecisionClient()
    decider.owner_id = owner_id
    decider.run_id = run_id
    decider.request_id = getattr(req, "request_id", None) or run_id

    state = {
        "question": clean_q[:1200],
        "paper_title": (title or "")[:200],
        "has_history": bool(getattr(req, "history", None)),
        "has_attachments": attachment_count > 0,
        "deep_research": bool(deep_research),
        "external_search": getattr(req, "external_search", "auto"),
        "paper_excerpt": (paper_excerpt or "")[:320],
    }
    probs = await decider.decide(
        purpose="orchestrate_scope",
        state=state,
        questions=ORCHESTRATION_QUESTIONS,
        timeout_seconds=8.0,
    )
    if not probs:
        return None, None

    # Defer ambiguous, refusal, personal-memory, anaphoric multi-turn, or external-literature
    # queries to full LLM scope so it can extract structured English `external_targets` and
    # `external_queries` instead of querying arXiv/OpenAlex with raw multilingual prose.
    has_history = bool(getattr(req, "history", None))
    anaphoric_history = has_history and (
        len(clean_q.split()) < 6
        or bool(_FAST_ANAPHORA_RE.search(clean_q))
        or (bool(_FAST_STYLE_FOLLOWUP_RE.search(clean_q)) and not bool(_FAST_SECTION_ANCHOR_RE.search(clean_q)))
    )
    ext_mode = getattr(req, "external_search", "auto")
    wants_external_defer = (
        ext_mode != "off"
        and (
            probs.get("needs_external_literature", 0.0) >= 0.40
            or ext_mode == "on"
            or bool(_EXPLICIT_EXTERNAL_LIT_RE.search(clean_q))
        )
    )
    if (
        probs.get("is_out_of_scope_or_ambiguous", 0.0) >= 0.60
        or wants_external_defer
        or anaphoric_history
        or bool(_FAST_MEMORY_RE.search(clean_q))
        or bool(_OWNED_LIBRARY_RE.search(clean_q))
        or (attachment_count > 0 and len(clean_q.split()) < 4)
    ):
        return None, probs

    lang = extract_requested_language(clean_q) or detect_question_language(clean_q)
    wants_external = probs.get("needs_external_literature", 0.0) >= 0.65 or getattr(req, "external_search", "auto") == "on"
    wants_ideas = probs.get("is_ideation_or_proposal", 0.0) >= 0.55
    wants_deep = probs.get("needs_deep_detail", 0.0) >= 0.65 or (deep_research and wants_ideas)

    scope: Literal["paper", "literature"] = "literature" if wants_external else "paper"
    source_scope: Literal["current_and_supplied", "external_literature"] = (
        "external_literature" if scope == "literature" else "current_and_supplied"
    )
    intent: Literal["analysis", "ideas"] = "ideas" if wants_ideas else "analysis"
    follow_up_policy: Literal["none", "optional"] = "none" if _NO_FOLLOWUP_RE.search(clean_q) else "optional"

    paper_query = (overview_query(clean_q, title) if scope == "paper" else None) or clean_q
    if _FAST_LIMITATION_RE.search(clean_q):
        paper_query = f"{clean_q} limitations constraints assumptions discussion evaluation scope"
    elif wants_ideas:
        paper_query = f"{clean_q} limitations future work conclusion gaps method"
    paper_query = paper_query[:512].strip()

    from backend.app.conversation_titles import topic_title

    short_title = " ".join((title or "").split()).strip()[:60]
    conv_title = topic_title(clean_q, title, intent=intent, language=lang)

    plan = ResearchPlan(
        scope=scope,
        source_scope=source_scope,
        follow_up_policy=follow_up_policy,
        intent=intent,
        skills=["ideas"] if wants_ideas else [],
        depth="deep" if wants_deep else ("concise" if follow_up_policy == "none" else None),
        paper_query=paper_query,
        resolved_question=clean_q[:1024],
        query=(f"{short_title} {clean_q}"[:256].strip() if scope == "literature" else ""),
        language=lang,
        acknowledgment=context_acknowledgment(lang),
        conversation_title=conv_title[:100],
    )
    return plan, probs


RECOVERY_QUESTIONS = {
    "needs_additional_retrieval": {
        "type": "noul",
        "instructions": (
            "The draft answer was flagged as partial because some detail was missing from the supplied passages, "
            "and additional uninspected passages remain in the paper. "
            "Should we run one targeted retrieval pass to fill the missing detail before finalizing the answer? "
            "Answer yes only if the missing detail is directly relevant to the user's question and likely present in the paper."
        ),
    },
}


async def decide_normal_recovery(
    question: str,
    draft_text: str,
    missing_hint: str,
    *,
    unused_count: int,
    owner_id: str,
    run_id: str,
    request_id: Optional[str] = None,
    client: Optional[DecisionClient] = None,
) -> Tuple[bool, str]:
    """Selective post-draft recovery gate using the configured decision model."""
    settings = get_settings()
    if (
        unused_count <= 0
        or not (missing_hint or "").strip()
        or settings.mock_providers
        or not settings.models.decision
        or (client is None and not (settings.decision_api_key and settings.decision_api_url))
    ):
        return False, ""

    decider = client or DecisionClient()
    decider.owner_id = owner_id
    decider.run_id = run_id
    decider.request_id = request_id or run_id

    state = {
        "question": " ".join((question or "").split())[:600],
        "missing_detail": " ".join((missing_hint or "").split())[:320],
        "draft_excerpt": " ".join((draft_text or "").split())[:500],
        "unused_passages_available": int(unused_count),
    }
    probs = await decider.decide(
        purpose="normal_recovery",
        state=state,
        questions=RECOVERY_QUESTIONS,
        timeout_seconds=6.0,
    )
    if not probs:
        return False, ""
    score = float(probs.get("needs_additional_retrieval", 0.0))
    if score >= 0.60:
        query = f"{question} {missing_hint}".strip()[:360]
        return True, query
    return False, ""
