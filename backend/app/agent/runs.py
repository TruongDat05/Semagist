"""Manage agent run lifecycle and results through FastAPI.

Store runs by owner, paper version, and request_id. A retry with the
same payload returns the existing run. Reusing request_id with a
different payload returns a conflict.

Load the owned paper and index before the bounded P1 pipeline. Record progress for
polling and pass cancellation and the deadline into the pipeline.
Publish results only when the current run state allows it.

Persist conversations and checked provenance for restoration. The configured
run-retention period does not automatically prune these saved conversations.
"""

import asyncio
from backend.app import policy as rights
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple
import hashlib
import json
import logging
import re
import uuid
import time
import weakref

from backend.app.core.config import CHAT_TOKEN_LIMIT
from backend.app.credits import chat_token_limit_for_plan, plan_status
from backend.app.core.db import get_connection, transaction
from backend.app.core.limits import check_budget_or_raise, check_quota_or_raise
from backend.app.core.schemas import EvidenceItem
from backend.app.agent.schemas import (
    AgentRunRequest,
    AgentRunResponse,
    RunState,
    AnswerBlock,
    StepProgress,
    AgentResult,
)
from backend.app.agent.self_healing import run_answering
from backend.app.agent.progress import operation

_active_run_tasks: Dict[Tuple[str, str], asyncio.Task] = {}
_run_event_listeners: Dict[Tuple[str, str], List[asyncio.Queue]] = {}
_run_event_history: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
_admission_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def _admission_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _admission_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _admission_locks[loop] = lock
    return lock


def publish_run_event(owner_id: str, run_id: str, event: Dict[str, Any]) -> None:
    """Broadcast an execution event to active listeners and record history for late subscribers."""
    key = (owner_id, run_id)
    history = _run_event_history.setdefault(key, [])
    from backend.app.core.public import public_payload
    from backend.app.core.runtime import runtime_policy
    policy = runtime_policy()
    event = public_payload(event)
    # Never retain raw streamed draft tokens in reconnect history; late subscribers
    # recover durable verified answer blocks from SQLite instead.
    if event.get("type") != "delta":
        history.append(event)
        del history[:-policy['sse_history_size']]
    for q in list(_run_event_listeners.get(key, [])):
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            # A slow connection reconnects to the durable run snapshot.
            while not q.empty():
                q.get_nowait()
            q.put_nowait({'type': 'resync'})


def register_run_listener(owner_id: str, run_id: str) -> Tuple[asyncio.Queue, List[Dict[str, Any]]]:
    """Register an SSE listener for an active or completed run."""
    key = (owner_id, run_id)
    from backend.app.core.runtime import runtime_policy
    from fastapi import HTTPException
    policy = runtime_policy()
    from backend.app.core.config import get_settings
    if sum(map(len, _run_event_listeners.values())) >= get_settings().capacity.max_sse_connections:
        raise HTTPException(503, 'Research connections are busy. Please retry shortly.', headers={'Retry-After': '2'})
    if sum(len(v) for (owner, _), v in _run_event_listeners.items() if owner == owner_id) >= policy['max_sse_per_user']:
        raise HTTPException(429, 'Too many research connections. Close another tab and retry.')
    q: asyncio.Queue = asyncio.Queue(maxsize=policy['sse_queue_size'])
    _run_event_listeners.setdefault(key, []).append(q)
    history = list(_run_event_history.get(key, []))
    return q, history


def unregister_run_listener(owner_id: str, run_id: str, q: asyncio.Queue) -> None:
    """Unregister an SSE listener."""
    key = (owner_id, run_id)
    if key in _run_event_listeners:
        try:
            _run_event_listeners[key].remove(q)
            if not _run_event_listeners[key]:
                _run_event_listeners.pop(key, None)
        except ValueError:
            pass


def conversation_history(chat_id, owner_id, question):
    """Keep the full transcript in SQLite; select relevant old turns plus recency."""
    if not chat_id:
        return []
    from backend.app.agent.scope import is_simplification_style
    from backend.app.retrieval.bm25 import LuceneBM25, tokenize_text
    rows = get_connection().execute("SELECT question, answer_blocks FROM runs WHERE chat_id = ? AND owner_id = ? AND status IN ('completed', 'partial', 'needs_clarification') ORDER BY created_at, rowid", (chat_id, owner_id)).fetchall()
    turns = [(r["question"], "\n\n".join(b["text"] for b in json.loads(r["answer_blocks"] or "[]"))) for r in rows if r["question"]]
    if not turns:
        return []
    recent = range(max(0, len(turns)-2), len(turns))
    selected = set(recent)
    if len(turns) > 2 and all(is_simplification_style(turns[i][0]) for i in recent):
        for i in range(len(turns) - 3, -1, -1):
            if not is_simplification_style(turns[i][0]):
                selected.add(i)
                break
    corpus = [tokenize_text(q + " " + a) for q,a in turns]
    if any(corpus):
        scores = LuceneBM25(corpus).get_scores(tokenize_text(question))
        relevant = sorted(set(range(len(turns))) - selected, key=lambda i: (scores[i], i), reverse=True)
        selected.update(i for i in relevant[:2] if scores[i] > 0)
    return [item for i in sorted(selected) for item in ({"role":"user","content":turns[i][0]}, {"role":"assistant","content":turns[i][1][:4096]})]

def chat_token_limit_for_owner(owner_id: str) -> int:
    try:
        return chat_token_limit_for_plan(plan_status(owner_id).get("plan"))
    except Exception:
        return CHAT_TOKEN_LIMIT


def get_chat_state(chat_id, owner_id):
    row = get_connection().execute("SELECT * FROM conversations WHERE chat_id = ? AND owner_id = ?", (chat_id, owner_id)).fetchone()
    if not row:
        return {}
    from backend.app.credits import is_admin_owner
    limit = max(int(row["token_limit"] or 0), chat_token_limit_for_owner(owner_id))
    used = int(row["tokens_used"] or 0)
    unlimited = is_admin_owner(owner_id)
    return {"chat_id": chat_id, "tokens_used": used, "token_limit": limit,
            "usage_estimated": bool(row["usage_estimated"]),
            "chat_exhausted": False if unlimited else (used >= limit or (bool(row["exhausted"]) and used >= limit))}


def settle_run_usage(run_id, owner_id, router):
    if router is None:
        return
    billed_attempts = [a for a in router.attempts if not getattr(a, "admission_denied", False)]
    router_total = sum(a.input_tokens + a.output_tokens for a in billed_attempts)
    usage_estimated = any(a.usage_estimated for a in billed_attempts)
    with transaction() as conn:
        ledger_row = conn.execute(
            "SELECT COALESCE(SUM(input_tokens + output_tokens), 0), MAX(usage_is_estimated) "
            "FROM usage_ledger WHERE owner_id = ? AND run_id = ?",
            (owner_id, run_id),
        ).fetchone()
        ledger_total = int(ledger_row[0] or 0) if ledger_row else 0
        total = max(router_total, ledger_total)
        if ledger_total > router_total and ledger_row and ledger_row[1] is not None:
            usage_estimated = usage_estimated or bool(ledger_row[1])
        row = conn.execute("SELECT chat_id,tokens_used FROM runs WHERE run_id = ? AND owner_id = ?", (run_id, owner_id)).fetchone()
        if row and row["chat_id"]:
            delta = max(0, total - (row["tokens_used"] or 0))
            conn.execute("UPDATE runs SET tokens_used = MAX(tokens_used, ?) WHERE run_id = ?", (total, run_id))
            conn.execute("UPDATE conversations SET tokens_used = tokens_used + ?, usage_estimated = MAX(usage_estimated, ?), exhausted = MAX(exhausted, ?) WHERE chat_id = ? AND owner_id = ?",
                         (delta, int(usage_estimated), int(router.budget_exhausted), row["chat_id"], owner_id))

def row_to_run_response(row: Any) -> AgentRunResponse:
    """Deserialize SQLite row to AgentRunResponse."""
    answer_blocks = None
    if row["answer_blocks"]:
        raw_blocks = json.loads(row["answer_blocks"])
        answer_blocks = [AnswerBlock(**b) for b in raw_blocks]

    evidence = None
    if row["evidence_ids"]:
        raw_ev = json.loads(row["evidence_ids"])
        evidence = [EvidenceItem(**e) for e in raw_ev]

    limitations = (
        row["limitations"]
        if ("limitations" in row.keys() and row["limitations"])
        else None
    )

    step_progress = None
    if "step_progress" in row.keys() and row["step_progress"]:
        try:
            raw_sp = json.loads(row["step_progress"])
            step_progress = [StepProgress(**s) for s in raw_sp]
        except Exception:
            pass

    options = json.loads(row['research_options'] or '{}') if 'research_options' in row.keys() else {}
    fb_row = None
    try:
        fb_row = get_connection().execute(
            "SELECT vote FROM user_feedback WHERE run_id = ? AND owner_id = ? AND vote IN ('like', 'dislike') ORDER BY id DESC LIMIT 1",
            (row["run_id"], row["owner_id"]),
        ).fetchone()
    except Exception:
        fb_row = None
    response = AgentRunResponse(
        run_id=row["run_id"],
        paper_id=row["paper_id"],
        status=RunState(row["status"]),
        retrieval_mode=row["retrieval_mode"],
        retrieval_fallback_reason=row["retrieval_fallback_reason"],
        serving_model=None,
        fallback_reason=None,
        limitations=limitations,
        answer_blocks=answer_blocks,
        evidence=evidence,
        step_progress=step_progress,
        error_message=row["error_message"],
        follow_ups=json.loads(row["follow_ups"] or "[]"),
        answering_metadata=json.loads(row["answering_metadata"]) if row["answering_metadata"] else None,
        user_feedback=fb_row["vote"] if fb_row and fb_row["vote"] in ("like", "dislike") else None,
        **get_chat_state(row["chat_id"], row["owner_id"]),
        **{key:options[key] for key in ('research_mode','response_depth','external_search','research_skills','research_depth','deep_research') if key in options},
    )
    from backend.app.core.public import public_payload
    return AgentRunResponse.model_validate(public_payload(response.model_dump(mode='json')))



async def _refine_conversation_title_bg(
    owner_id: str,
    chat_id: str,
    run_id: str,
    question: str,
    paper_title: str,
    language: str,
) -> None:
    """Fire-and-forget Turn-1 thematic title refiner (0ms latency impact on response)."""
    try:
        from backend.app.core.config import get_settings
        from backend.app.conversation_titles import clean_title
        from backend.app.providers.client import LLMClient

        settings = get_settings()
        if settings.mock_providers or not chat_id or not question.strip():
            return
        lang_hint = "Vietnamese" if language == "vi" else "the same language as the user's question"
        prompt = (
            f"Create a concise 3-to-7-word thematic topic title in {lang_hint} for a research conversation "
            f"about this paper.\n"
            f"Rules:\n"
            f"- Summarize the topic/theme; NEVER copy the user's question verbatim and NEVER end with a question mark.\n"
            f"- Return ONLY the plain title text with no quotes, markdown, or prefix.\n"
            f"Paper: {(paper_title or '')[:160]}\n"
            f"User question: {question[:300]}"
        )
        client = LLMClient()
        client.owner_id = owner_id
        client.run_id = run_id
        client.request_id = f"{run_id}:title"
        client.expected_stage = "conversation_title"
        resp = await asyncio.wait_for(
            client.stream_markdown(
                model=settings.models.generator,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=128,
                enable_reasoning=False,
                timeout_seconds=8.0,
            ),
            timeout=9.0,
        )
        raw = (resp.get("text") or "").strip()
        refined = clean_title(raw.splitlines()[0] if raw else "").rstrip("?.! ")
        norm_q = " ".join(question.lower().rstrip("?.! ").split())
        if not refined or len(refined) < 4 or refined.lower() == norm_q:
            return
        with transaction() as conn:
            first_row = conn.execute(
                "SELECT run_id FROM runs WHERE chat_id=? AND owner_id=? ORDER BY created_at, rowid LIMIT 1",
                (chat_id, owner_id),
            ).fetchone()
            if first_row and first_row["run_id"] == run_id:
                conn.execute(
                    "UPDATE conversations SET title=? WHERE chat_id=? AND owner_id=?",
                    (refined, chat_id, owner_id),
                )
    except Exception:
        return


@rights.worker()
async def _execute_run_worker(
    run_id: str,
    req: AgentRunRequest,
    owner_id: str,
) -> None:
    """Background task worker executing pipeline, handling cancellation and failures."""
    conn = get_connection()
    router = None
    accounted = False
    warm_task = None
    try:
        # Check if cancelled before starting
        cursor = conn.execute(
            "SELECT status, deadline FROM runs WHERE run_id = ? AND owner_id = ?",
            (run_id, owner_id),
        )
        row = cursor.fetchone()
        if not row or row["status"] == RunState.CANCELLED.value:
            return

        remaining_seconds = max(0, (datetime.fromisoformat(row["deadline"]) - datetime.now(timezone.utc)).total_seconds())
        with transaction() as tx_conn:
            tx_conn.execute(
                "UPDATE runs SET status = ?, updated_at = ? WHERE run_id = ? AND owner_id = ? AND status != ?",
                (
                    RunState.RUNNING.value,
                    datetime.now(timezone.utc).isoformat(),
                    run_id,
                    owner_id,
                    RunState.CANCELLED.value,
                ),
            )
        publish_run_event(owner_id, run_id, {"type": "status", "status": "running"})

        progress_steps = {}
        progress_started = time.monotonic()
        emitted_block_indices = set()
        def handle_event(ev: Dict[str, Any]):
            if ev.get('type') in {'activity', 'acknowledgment', 'reasoning_summary', 'evidence_verification', 'answer_streaming', 'completion'}:
                ev = dict(ev)
                event_type = ev['type']
                if event_type == 'activity':
                    if ev['state'] in {'verifying_citations', 'audit0', 'audit1'}:
                        event_type = 'evidence_verification'
                    elif ev['state'] == 'synthesizing_answer':
                        event_type = 'answer_streaming'
                ev['event_type'] = event_type
                ev['elapsed_ms'] = round((time.monotonic() - progress_started) * 1000)
                key = ev.get("operation_id", ev["state"])
                ev['operation_id'] = key
                previous = progress_steps.get(key)
                ev['started_ms'] = previous.started_ms if previous else ev['elapsed_ms']
                progress_steps[key] = StepProgress(step_index=previous.step_index if previous else len(progress_steps),
                    action_name=ev["state"], message=ev["message"], phase=ev.get("phase"), operation_id=key,
                    event_type=event_type, started_ms=ev['started_ms'], elapsed_ms=ev['elapsed_ms'], duration_ms=ev.get('duration_ms'))
                with transaction() as tx:
                    tx.execute("UPDATE runs SET step_progress=? WHERE run_id=? AND owner_id=? AND status='running'",
                        (json.dumps([s.model_dump() for s in progress_steps.values()]),run_id,owner_id))
            elif ev.get("type") == "answer_block":
                status_row = conn.execute("SELECT status FROM runs WHERE run_id = ? AND owner_id = ?", (run_id, owner_id)).fetchone()
                if status_row and status_row["status"] == RunState.CANCELLED.value:
                    return
                if ev.get("verified"):
                    emitted_block_indices.add(ev.get("index"))
            publish_run_event(owner_id, run_id, ev)

        from backend.app.core.config import get_settings
        async with asyncio.timeout(remaining_seconds):
            for paper_id in (req.paper_id, *req.comparison_paper_ids):
                rights.owned(paper_id, owner_id, "cache", "index", "ai", "external", "quote", "embed")
            from backend.app.agent.scope import fast_plan_normal_question, plan_research, REFUSALS
            from backend.app.agent.model_router import ModelRouter
            from backend.app.providers.client import LLMClient
            from backend.app.cache.paper_store import get_paper_status, get_paper_chunks, get_bm25_index
            from backend.app.user_state import personal_evidence, remember_result, memory_context
            from backend.app.agent.research import RESEARCH_FIELDS, research_settings, supplemental_sources
            from functools import partial
            from backend.app.agent.scope import context_acknowledgment, paper_part_of_mixed_request, simplification_plan
            paper_part = paper_part_of_mixed_request(req.question)
            if paper_part:
                req = req.model_copy(update={'question': paper_part})
            paper_title = get_paper_status(req.paper_id, owner_id).title
            followup = simplification_plan(req, paper_title)
            topic = followup.paper_query if followup else req.question
            personal_sources = personal_evidence(owner_id, topic, req.paper_id)
            supplied_memory_ids = {source.passage_id for source in personal_sources}
            chat = get_chat_state(req.chat_id, owner_id)
            settings = get_settings()
            chat_limit = chat.get("token_limit") or chat_token_limit_for_owner(owner_id)
            deep_research = bool(req.deep_research)
            router = ModelRouter(token_budget=chat_limit - chat.get("tokens_used", 0),
                                 settings=settings, deep_research=deep_research)
            gateway = LLMClient()
            gateway.owner_id, gateway.request_id, gateway.run_id = owner_id, req.request_id, run_id
            started = time.monotonic()
            deadline = time.monotonic() + remaining_seconds
            attachment_spans = []
            if req.images:
                from backend.app.agent.vision import extract_attachments
                with operation(handle_event, 'reading_images', 'Reading attached images…', completed=lambda: 'Visual observations extracted.'):
                    attachment_spans = await extract_attachments(
                        req.images,
                        req.question,
                        owner_id=owner_id,
                        run_id=run_id,
                        request_id=req.request_id,
                        router=router,
                        deadline=deadline,
                        on_progress=lambda idx, total: handle_event({
                            'type': 'activity',
                            'state': 'reading_images',
                            'operation_id': 'reading_images',
                            'phase': 'started',
                            'message': f'Reading attached image {idx} of {total}…',
                        }),
                    )
            # Pre-warm paper chunks and BM25 index concurrently while scope routing runs
            def _warm_paper_cache():
                loaded = get_paper_chunks(req.paper_id, owner_id)
                bm25 = get_bm25_index(req.paper_id, owner_id)
                top_bm25 = [c for c, _ in bm25.search(topic, top_k=3)] if bm25 and len(loaded) > 4 else []
                return loaded, top_bm25
            warm_chunks, top_bm25 = await asyncio.to_thread(_warm_paper_cache)
            seen_warm = {c.parent_passage_id for c in warm_chunks[:4]}
            context_chunks = [*warm_chunks[:4], *[c for c in top_bm25 if c.parent_passage_id not in seen_warm][:2]]
            excerpt_limit = 900 if deep_research else 700
            paper_excerpt = "\n".join(c.text for c in context_chunks if c.text.strip())[:excerpt_limit]
            notes_ctx = memory_context(personal_sources)
            scope_context = "\n\n".join(part for part in (notes_ctx, f"Open paper opening excerpt:\n{paper_excerpt}" if paper_excerpt else "") if part)
            from backend.app.retrieval.figures import figure_number, requested_figures
            if not req.images and requested_figures(topic):
                figure_inventory = list(dict.fromkeys(figure_number(c) for c in warm_chunks if figure_number(c)))
                scope_context = 'Open paper figure index (not uploaded attachments): ' + ', '.join('Figure '+n for n in figure_inventory[:30]) + '\n\n' + scope_context
            if attachment_spans:
                scope_context = '\n\n'.join(s.text for s in attachment_spans) + '\n\n' + scope_context
            with operation(handle_event, 'checking_scope', 'Checking the question and paper context…',
                           completed=lambda: 'Checked the question and paper context.'):
                # True V2 MetaHarness 3-tier orchestration:
                # Tier 0: 0ms deterministic fast-path for unambiguous single-paper Normal queries.
                # Tier 1: optional configured decision model for borderline, visual, ideation, or Deep queries.
                # Tier 2: LLM plan_research ONLY when Decider defers (refusal/clarify/anaphoric history/comparison).
                plan = followup or (
                    fast_plan_normal_question(req, paper_title, attachment_count=len(req.images))
                    if (not settings.mock_providers and not deep_research)
                    else None
                )
                if plan is None:
                    from backend.app.agent.decision import orchestrate_with_decider
                    decided_plan, _decider_probs = await orchestrate_with_decider(
                        req,
                        paper_title,
                        paper_excerpt,
                        owner_id=owner_id,
                        run_id=run_id,
                        attachment_count=len(req.images),
                        deep_research=deep_research,
                    )
                    if decided_plan is not None:
                        plan = decided_plan
                    else:
                        plan = await plan_research(req.model_copy(update={'images': []}), paper_title,
                                                   router, gateway, deadline, owner_id, run_id,
                                                   scope_context, attachment_count=len(req.images))
                from backend.app.conversation_titles import save_conversation_title
                try:
                    with transaction() as title_conn:
                        save_conversation_title(title_conn,owner_id,req.chat_id,run_id,plan.conversation_title)
                except Exception as title_error:
                    logging.getLogger(__name__).warning('Conversation title skipped (error_type=%s).',type(title_error).__name__)
                if (
                    not settings.mock_providers
                    and not getattr(req, 'history', None)
                    and plan.scope not in {'refuse', 'clarify'}
                ):
                    asyncio.create_task(
                        _refine_conversation_title_bg(
                            owner_id, req.chat_id, run_id, req.question, paper_title, plan.language
                        )
                    )
                # English routing keywords also retrieve multilingual research notes.
                personal_sources = personal_evidence(owner_id,
                    topic + ' ' + plan.resolved_question + ' ' + plan.paper_query, req.paper_id)
                supplied_memory_ids.update(source.passage_id for source in personal_sources)
            if req.images and not attachment_spans:
                clearer = {
                    'vi': 'Tôi không đọc rõ hình ảnh đính kèm. Bạn có thể gửi ảnh rõ hơn hoặc cắt phần cần hỏi không?',
                    'en': 'I could not read the attached image clearly. Please upload a clearer image or crop the relevant text, table, or figure.',
                }.get(plan.language, 'I could not read the attached image clearly. Please upload a clearer image or crop the relevant area.')
                result = AgentResult(run_id=run_id,paper_id=req.paper_id,status=RunState.NEEDS_CLARIFICATION,
                    answer_blocks=[AnswerBlock(text=clearer)],serving_model=router.get_active_model())
            elif plan.scope == "refuse":
                base_refusal = REFUSALS.get(plan.language, REFUSALS["en"])
                extra_note = (getattr(plan, "refusal_note", "") or "").strip()
                limitation = extra_note or base_refusal
                result = AgentResult(run_id=run_id, paper_id=req.paper_id, status=RunState.REFUSED,
                                     answer_blocks=[AnswerBlock(text=limitation)],
                                     serving_model=router.get_active_model())
            elif plan.scope == "clarify":
                result = AgentResult(run_id=run_id,paper_id=req.paper_id,status=RunState.NEEDS_CLARIFICATION,
                    answer_blocks=[AnswerBlock(text=plan.clarifying_question)],serving_model=router.get_active_model())
            else:
                workflow = plan.workflow(req.question)
                figures = requested_figures(topic)
                db_history = conversation_history(req.chat_id, owner_id, plan.resolved_question or topic) if req.chat_id else []
                from backend.app.agent.scope import _FAST_ANAPHORA_RE, _FAST_STYLE_FOLLOWUP_RE
                is_ctx_followup = bool(
                    db_history and (followup or _FAST_ANAPHORA_RE.search(req.question) or _FAST_STYLE_FOLLOWUP_RE.search(req.question))
                )
                if is_ctx_followup:
                    acknowledgment = ('Đã kiểm tra ngữ cảnh hội thoại.' if plan.language == 'vi'
                                      else 'Checked the conversation context.')
                elif figures:
                    acknowledgment = (f'Đã xác định Hình {figures[0]} trong câu hỏi.' if plan.language == 'vi'
                                      else f'Identified Figure {figures[0]} in the question.')
                else:
                    acknowledgment = context_acknowledgment(plan.language)
                acknowledgment = re.sub(r'(?<!\.)\.{2}$', '.', acknowledgment.strip())
                handle_event({'type': 'acknowledgment', 'state': 'acknowledgment', 'phase': 'completed', 'message': acknowledgment})
                resolved_settings = research_settings(settings, workflow.depth, deep_research=deep_research)
                router.configure_for_mode(resolved_settings, deep_research=deep_research)
                deadline = min(deadline, started + resolved_settings.limits.turn_timeout_seconds)
                if deep_research:
                    # Let the controller retain its last verified snapshot and
                    # persist the result before the outer worker timeout fires.
                    deadline -= 2.0
                options = {**req.model_dump(include=RESEARCH_FIELDS),
                           'research_skills': list(workflow.skills), 'research_depth': workflow.depth,
                           'source_scope': plan.source_scope, 'follow_up_policy': plan.follow_up_policy,
                           'deep_research': deep_research}
                paper_figure_spans, figure_notices = [], []
                figure_question = req.question + '\n' + (plan.resolved_question or plan.paper_query)
                if not req.images and requested_figures(figure_question):
                    from backend.app.agent.paper_figures import extract_paper_figures
                    with operation(handle_event, 'reading_paper_figures', 'Reading the requested paper figures…',
                                   completed=lambda: 'Paper figure reading finished.'):
                        paper_figure_spans, figure_notices = await extract_paper_figures(figure_question,
                            chunks=warm_chunks, paper_id=req.paper_id, owner_id=owner_id, run_id=run_id,
                            request_id=req.request_id, router=router, deadline=deadline)
                with transaction() as tx:
                    tx.execute('UPDATE runs SET research_options=? WHERE run_id=? AND owner_id=?',
                               (json.dumps(options), run_id, owner_id))
                result = await run_answering(run_id,req.paper_id,owner_id,req.question,
                    method_id="P1",router=router,gateway=gateway,deadline=deadline,on_event=handle_event,settings=resolved_settings,
                    initial_query=plan.resolved_question or plan.paper_query or req.question,
                    question_focus=plan.resolved_question or (plan.paper_query if req.history else None),
                    response_intent='ideas' if workflow.allows_proposals else 'analysis',response_language=plan.language,
                    workflow=workflow, paper_facets=plan.paper_facets,
                    supplemental_spans=[*attachment_spans, *paper_figure_spans],
                    source_notices=[*(['Image observations are machine-interpreted attachment evidence, not verified quotations from the paper.'] if attachment_spans else []), *figure_notices],
                    conversation_context=db_history,
                    user_memory=memory_context(personal_sources),
                    supplemental_retrieval=partial(supplemental_sources, req, plan, owner_id, run_id,
                                                   deadline, handle_event, workflow=workflow),
                    stream_tokens=True,
                    deep_research=deep_research,
                    read_complete_source=deep_research and plan.source_scope=='current_and_supplied' and not attachment_spans,
                    follow_up_policy=plan.follow_up_policy)
                if paper_part:
                    notice = {
                        'vi': 'Mình không thể viết, sửa hoặc chạy mã theo yêu cầu.',
                        'fr': 'Je ne peux pas écrire, modifier ou exécuter le code demandé.',
                    }.get(plan.language, 'I can’t write, modify or run the requested code.')
                    result.answer_blocks.append(AnswerBlock(text=notice))

        cursor = conn.execute(
            "SELECT status FROM runs WHERE run_id = ? AND owner_id = ?",
            (run_id, owner_id),
        )
        row = cursor.fetchone()
        if row and row["status"] == RunState.CANCELLED.value:
            return

        rights.recheck()
        handle_event({'type': 'completion', 'state': 'completion', 'phase': 'completed', 'message': 'Research finished.'})
        finish_time = datetime.now(timezone.utc).isoformat()
        blocks_json = json.dumps([b.model_dump() for b in result.answer_blocks])
        evidence_json = json.dumps([e.model_dump() for e in result.evidence])

        with transaction() as tx_conn:
            tx_conn.execute(
                """
                UPDATE runs SET
                    status = ?,
                    retrieval_mode = ?,
                    retrieval_fallback_reason = ?,
                    serving_model = ?,
                    fallback_reason = ?,
                    limitations = ?,
                    error_message = ?,
                    answer_blocks = ?,
                    evidence_ids = ?,
                    follow_ups = ?,
                    answering_metadata = ?,
                    verification_trace = ?,
                    updated_at = ?
                WHERE run_id = ? AND owner_id = ? AND status != ?
                """,
                (
                    result.status.value,
                    result.retrieval_mode,
                    result.retrieval_fallback_reason,
                    result.serving_model,
                    result.fallback_reason,
                    result.limitations,
                    result.error_message,
                    blocks_json,
                    evidence_json,
                    json.dumps(result.follow_ups),
                    result.answering_metadata.model_dump_json() if result.answering_metadata else None,
                    result.verification_trace.model_dump_json() if result.verification_trace else None,
                    finish_time,
                    run_id,
                    owner_id,
                    RunState.CANCELLED.value,
                ),
            )
            if tx_conn.execute("SELECT changes()").fetchone()[0] == 0:
                return
        settle_run_usage(run_id, owner_id, router)
        accounted = True
        # No await between the terminal-state guard, final write and memory admission.
        # Cancellation is terminal and can never leave a draft in memory.
        try:
            remember_result(owner_id, req, result, updates=plan.memory_updates,
                memory_ids=supplied_memory_ids)
        except Exception as memory_error:
            logging.getLogger(__name__).warning('Research memory admission skipped (error_type=%s).', type(memory_error).__name__)
        # Streaming releases complete, audited blocks. Draft tokens never cross
        # the trust boundary, and math delimiters remain intact for the reader.
        verified = bool(result.answering_metadata and result.answering_metadata.verification_state in {'verified','initial_only'})
        for index, block in enumerate(result.answer_blocks):
            if index in emitted_block_indices:
                continue
            publish_run_event(owner_id,run_id,{'type':'answer_block','index':index,'block':block.model_dump(mode='json'),
                'evidence':[e.model_dump(mode='json') for e in result.evidence if e.passage_id in block.evidence_ids],
                'verified':verified})
        publish_run_event(owner_id, run_id, {"type":"done", **get_run(run_id,owner_id).model_dump(mode="json")})
    except asyncio.CancelledError:
        if router is not None and hasattr(router,"answering_summary"):
            summary, trace = router.answering_summary, router.answering_trace
            summary.stop_reason, summary.answer_outcome = "cancelled", None
            trace.attempts = [attempt.model_dump(mode="json") for attempt in router.attempts]
            trace.decisions.append("cancelled")
            with transaction() as tx:
                tx.execute("UPDATE runs SET answering_metadata=?, verification_trace=? WHERE run_id=? AND owner_id=?",
                           (summary.model_dump_json(),trace.model_dump_json(),run_id,owner_id))
        with transaction() as tx_conn:
            tx_conn.execute(
                "UPDATE runs SET status = ?, updated_at = ? WHERE run_id = ? AND owner_id = ?",
                (
                    RunState.CANCELLED.value,
                    datetime.now(timezone.utc).isoformat(),
                    run_id,
                    owner_id,
                ),
            )
        settle_run_usage(run_id, owner_id, router)
        accounted = True
        publish_run_event(owner_id, run_id, {"type": "status", "status": "cancelled", **get_chat_state(req.chat_id, owner_id)})
        raise
    except Exception as err:
        logging.getLogger(__name__).warning("Agent run %s failed (error_type=%s)", run_id, type(err).__name__)
        from backend.app.agent.model_router import public_run_error
        from backend.app.agent.scope import detect_question_language
        err_lang = detect_question_language(req.question)
        is_budget_or_credit = (
            isinstance(err, TimeoutError)
            or getattr(err, "admission_denied", False)
            or getattr(err, "status_code", None) in (402, 429)
            or "budget" in str(err).lower()
        )
        message = public_run_error("budget_limited" if is_budget_or_credit else "generation_error", err, language=err_lang)
        if router is not None and hasattr(router,"answering_summary"):
            summary, trace = router.answering_summary, router.answering_trace
            summary.stop_reason = "budget_limited" if is_budget_or_credit else "generation_error"
            summary.answer_outcome = None
            trace.attempts = [attempt.model_dump(mode="json") for attempt in router.attempts]
            trace.decisions.append(summary.stop_reason)
            with transaction() as tx:
                tx.execute("UPDATE runs SET answering_metadata=?, verification_trace=? WHERE run_id=? AND owner_id=?",
                           (summary.model_dump_json(),trace.model_dump_json(),run_id,owner_id))
        with transaction() as tx_conn:
            tx_conn.execute(
                "UPDATE runs SET status = ?, error_message = ?, updated_at = ? WHERE run_id = ? AND owner_id = ? AND status != ?",
                (
                    RunState.FAILED.value,
                    message,
                    datetime.now(timezone.utc).isoformat(),
                    run_id,
                    owner_id,
                    RunState.CANCELLED.value,
                ),
            )
            failed_recorded = tx_conn.execute("SELECT changes()").fetchone()[0] > 0
        settle_run_usage(run_id, owner_id, router)
        accounted = True
        if failed_recorded:
            publish_run_event(owner_id, run_id, {"type": "error", "error": message, **get_chat_state(req.chat_id, owner_id)})
    finally:
        if warm_task is not None and not warm_task.done():
            warm_task.cancel()
            await asyncio.gather(warm_task, return_exceptions=True)
        if not accounted:
            settle_run_usage(run_id, owner_id, router)
        _active_run_tasks.pop((owner_id, run_id), None)
        # Terminal answers are durable in SQLite; do not retain their stream forever.
        _run_event_history.pop((owner_id, run_id), None)


async def create_or_get_run(
    req: AgentRunRequest,
    owner_id: str,
) -> Tuple[Optional[AgentRunResponse], bool, bool]:
    """Create a new run or return existing run for idempotent request.

    Returns:
        (response, is_new, is_conflict)
    """
    from backend.app.cache.paper_store import get_paper_status
    from backend.app.core.config import get_settings
    from fastapi import HTTPException
    paper = get_paper_status(req.paper_id, owner_id)
    if not paper:
        raise HTTPException(404, "Paper not found or unauthorized")
    rights.require(paper.arxiv_id + paper.version, "cache", "index", "ai", "external", "quote", "embed")
    if not paper.lexical_ready:
        raise HTTPException(409, "Paper is not ready")
    from backend.app.agent.research import request_fingerprint_payload, research_settings, RESEARCH_FIELDS
    from backend.app.core.runtime import runtime_policy
    fingerprint = hashlib.sha256(json.dumps(request_fingerprint_payload(req), sort_keys=True).encode()).hexdigest()

    if req.images and not get_settings().models.vision:
        raise HTTPException(422, 'Image input is not configured. Set VISION_MODEL to enable visual extraction.')
    for other_id in req.comparison_paper_ids:
        other = get_paper_status(other_id, owner_id)
        if not other:
            raise HTTPException(404, 'Comparison paper not found or unauthorized')
        rights.require(other.arxiv_id + other.version, "cache", "index", "ai", "external", "quote", "embed")
        if not other.lexical_ready:
            raise HTTPException(409, 'Comparison paper is not ready')

    async with _admission_lock():
        conn = get_connection()
        cursor = conn.execute(
            "SELECT * FROM runs WHERE owner_id = ? AND request_id = ?",
            (owner_id, req.request_id),
        )
        existing = cursor.fetchone()

        if existing:
            if existing["request_fingerprint"] == fingerprint:
                return row_to_run_response(existing), False, False
            else:
                return None, False, True

        chat_id = req.chat_id or f"chat_{uuid.uuid4().hex}"
        chat = get_chat_state(chat_id, owner_id)
        if req.chat_id and not chat:
            raise HTTPException(404, "Chat not found or unauthorized")
        if chat.get("chat_exhausted"):
            raise HTTPException(409, "This chat has reached its token budget. Start a new chat.")
        if conn.execute("SELECT 1 FROM runs WHERE chat_id = ? AND status IN ('queued', 'running')", (chat_id,)).fetchone():
            raise HTTPException(409, "A question is already running in this chat")

        policy = runtime_policy()
        active_rows = conn.execute("SELECT owner_id FROM runs WHERE status IN ('queued', 'running')").fetchall()
        live_tasks = [(k, t) for k, t in _active_run_tasks.items() if not t.done()]
        active_total = max(len(active_rows), len(live_tasks))
        active_user = max(
            sum(1 for r in active_rows if r["owner_id"] == owner_id),
            sum(1 for (o, _), _ in live_tasks if o == owner_id),
        )
        if active_total >= policy['max_active_runs'] or active_user >= policy['max_runs_per_user']:
            raise HTTPException(429, 'Research is busy. Wait for an active question to finish.', headers={'Retry-After': '5'})

        from backend.app.core.capacity import ensure_work_capacity
        ensure_work_capacity()

        # Check user/system budget limits and consume agent_turns quota only after admission checks pass.
        try:
            check_budget_or_raise(owner_id)
            if not get_settings().mock_providers:
                from backend.app.credits import rolling_quotas, _deny
                quotas_now = rolling_quotas(owner_id)
                for win in ("7d", "5h"):
                    q = quotas_now.get(win)
                    if q and not q.get("unlimited") and q["remaining"] <= 0:
                        msg = (
                            "You have reached your weekly token quota (7 days). Check Usage for recovery times or top up Credits."
                            if win == "7d"
                            else "You have reached your token quota for the current 5-hour window. Check Usage for recovery times or top up Credits."
                        )
                        _deny("ROLLING_TOKEN_LIMIT", msg, quota_window=win)
            check_quota_or_raise(owner_id, "agent_turns")
        except HTTPException as exc:
            from backend.app.agent.model_router import public_run_error
            from backend.app.agent.scope import detect_question_language
            localized = public_run_error("budget_limited", exc, language=detect_question_language(req.question))
            detail = exc.detail
            if isinstance(detail, dict):
                exc.detail = {**detail, "message": localized}
            else:
                exc.detail = {"code": "QUOTA_OR_BUDGET_REACHED", "message": localized}
            raise

        run_id = f"run_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc)
        deadline = now + timedelta(seconds=research_settings(get_settings(), 'deep', deep_research=bool(req.deep_research)).limits.turn_timeout_seconds)

        # Insert initial queued record
        with transaction() as tx_conn:
            if tx_conn.execute("SELECT 1 FROM runs WHERE chat_id = ? AND status IN ('queued', 'running')", (chat_id,)).fetchone():
                raise HTTPException(409, "A question is already running in this chat")
            if not req.chat_id:
                tx_conn.execute(
                    "INSERT INTO conversations (chat_id, owner_id, paper_id, token_limit) VALUES (?, ?, ?, ?)",
                    (chat_id, owner_id, req.paper_id, chat_token_limit_for_owner(owner_id)),
                )
            elif not tx_conn.execute("SELECT 1 FROM conversations WHERE chat_id = ? AND owner_id = ? AND paper_id = ?", (chat_id, owner_id, req.paper_id)).fetchone():
                previous = tx_conn.execute("SELECT p.arxiv_id, p.version FROM conversations c JOIN papers p ON c.paper_id = p.paper_id WHERE c.chat_id = ? AND c.owner_id = ?", (chat_id, owner_id)).fetchone()
                if not previous or previous["arxiv_id"] != paper.arxiv_id or previous["version"] != paper.version:
                    raise HTTPException(404, "Chat does not belong to this paper")
                tx_conn.execute("UPDATE conversations SET paper_id = ? WHERE chat_id = ? AND owner_id = ?", (req.paper_id, chat_id, owner_id))
            tx_conn.execute(
                """
                INSERT INTO runs (
                    run_id, owner_id, paper_id, request_id, request_fingerprint,
                    status, created_at, updated_at, deadline, chat_id, question, images, research_options
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    owner_id,
                    req.paper_id,
                    req.request_id,
                    fingerprint,
                    RunState.QUEUED.value,
                    now.isoformat(),
                    now.isoformat(),
                    deadline.isoformat(),
                    chat_id,
                    req.question,
                    json.dumps([image.model_dump() for image in req.images]),
                    json.dumps(req.model_dump(include=RESEARCH_FIELDS)),
                ),
            )

        worker_req = req.model_copy(update={"chat_id": chat_id, "history": conversation_history(chat_id, owner_id, req.question) or req.history})
        task = asyncio.create_task(_execute_run_worker(run_id, worker_req, owner_id))
        key = (owner_id, run_id)
        task.add_done_callback(lambda done_task, task_key=key: _active_run_tasks.pop(task_key, None) if _active_run_tasks.get(task_key) is done_task else None)
        _active_run_tasks[key] = task

    return (
        AgentRunResponse(
            run_id=run_id,
            paper_id=req.paper_id,
            status=RunState.QUEUED,
            research_mode=req.research_mode,
            response_depth=req.response_depth,
            external_search=req.external_search,
            deep_research=bool(req.deep_research),
            **get_chat_state(chat_id, owner_id),
        ),
        True,
        False,
    )


def get_run(run_id: str, owner_id: str) -> Optional[AgentRunResponse]:
    """Retrieve owner-scoped run response by run_id."""
    conn = get_connection()
    cursor = conn.execute(
        """SELECT run_id, owner_id, paper_id, status, retrieval_mode, retrieval_fallback_reason,
                  limitations, answer_blocks, evidence_ids, step_progress, error_message,
                  follow_ups, answering_metadata, chat_id, research_options
           FROM runs WHERE run_id = ? AND owner_id = ?""",
        (run_id, owner_id),
    )
    row = cursor.fetchone()
    return row_to_run_response(row) if row else None


def cancel_run(run_id: str, owner_id: str) -> Optional[AgentRunResponse]:
    """Mark an active run as cancelled and cancel any in-flight background task."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT * FROM runs WHERE run_id = ? AND owner_id = ?",
            (run_id, owner_id),
        )
        row = cursor.fetchone()
        if not row:
            return None

        if row["status"] not in {RunState.QUEUED.value,RunState.RUNNING.value}:
            return row_to_run_response(row)

        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE runs SET status = ?, updated_at = ? WHERE run_id = ? AND owner_id = ?",
            (RunState.CANCELLED.value, now, run_id, owner_id),
        )

    publish_run_event(owner_id, run_id, {"type": "status", "status": "cancelled"})
    _run_event_history.pop((owner_id, run_id), None)

    task = _active_run_tasks.get((owner_id, run_id))
    if task and not task.done():
        task.cancel()

    return get_run(run_id, owner_id)


def cancel_paper_runs(
    paper_id: str,
    owner_id: str,
    db_path: Optional[str] = None,
) -> None:
    """Cancel all active runs and tasks associated with a paper."""
    conn = get_connection(db_path)
    cursor = conn.execute(
        "SELECT run_id FROM runs WHERE paper_id = ? AND owner_id = ? AND status IN ('queued', 'running')",
        (paper_id, owner_id),
    )
    for row in cursor.fetchall():
        cancel_run(row["run_id"], owner_id)


async def shutdown_runs():
    loop = asyncio.get_running_loop()
    tasks = [t for t in list(_active_run_tasks.values()) if not t.done() and t.get_loop() is loop]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _active_run_tasks.clear()
    _run_event_history.clear()
    _run_event_listeners.clear()


def recover_interrupted_runs():
    with transaction() as conn:
        conn.execute("UPDATE runs SET status='failed', error_message='Research was interrupted. Please submit a new question.', updated_at=? WHERE status IN ('queued','running')", (datetime.now(timezone.utc).isoformat(),))
