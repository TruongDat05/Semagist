"""Shared B0/B1/B2/P1 answering; final-only release with at most one repair.

This module returns a result. Product lifecycle, persistence and memory remain
with the authenticated worker; the evaluator calls this exact implementation.
"""
import asyncio
import inspect
import json
import re
import time
from backend.app.agent.schemas import (AgentResult, AnswerBlock, RunState, DraftAnswer,
    QuestionAspect, GroundingSummary, AnsweringTrace)
from backend.app.agent.model_router import ModelRouter, generate_reliably, stream_bounded, estimate_input_tokens, public_run_error
from backend.app.agent.prompts import (
    DRAFT_PROMPT,
    AUDIT_PROMPT,
    CORRECTION_PROMPT,
    build_stage_messages,
    build_streaming_messages,
    build_deep_audit_messages,
    build_deep_revision_messages,
)
from backend.app.agent.verification import (
    _localized_abstention_message,
    _strip_trailing_control_tags,
    _discloses_missing_evidence,
    draft_hash,
    release_supported,
    valid_recovery_queries,
    validate_report,
    verify_streamed_markdown,
)
from backend.app.core.config import get_settings
from backend.app.providers.client import LLMClient
from backend.app.retrieval.context import canonical, digest, pack_evidence, full_paper_view, view_evidence, retrieval_key, make_span
from backend.app.retrieval.context import merge_source_views
from backend.app.retrieval.hybrid import retrieve_hybrid
from backend.app.agent.progress import operation


def _parse_deep_audit_json(raw_text: str) -> dict:
    """Safely parse compact V2 deep claim-audit JSON, degrading cleanly on malformed output."""
    cleaned = (raw_text or '').strip()
    if cleaned.startswith('```'):
        cleaned = cleaned.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict) or not isinstance(parsed.get('needs_revision'), bool):
        raise ValueError('Claim audit requires a boolean verdict')
    audit = {}
    for key in ('missing_aspects', 'contradictions', 'unsupported_claims'):
        items = parsed.get(key)
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ValueError('Invalid claim audit findings')
        audit[key] = [item.strip() for item in items if item.strip()][:5]
    # An inconsistent "pass" cannot cancel the auditor's concrete findings.
    audit['needs_revision'] = parsed['needs_revision'] or any(audit.values())
    query = parsed.get('recovery_query', '')
    if not isinstance(query, str):
        raise ValueError('Invalid audit query')
    audit['recovery_query'] = query.strip()[:240]
    if isinstance(parsed.get('local_edit'), dict):
        audit['local_edit'] = parsed['local_edit']
    return audit


def _local_revision(draft, audit, view):
    """Apply one self-contained cited prose correction or defer to full revision."""
    edit = audit.get('local_edit') or {}
    if (not audit['needs_revision'] or audit['missing_aspects'] or audit['recovery_query']
            or len(audit['contradictions']) + len(audit['unsupported_claims']) != 1):
        return None
    old, new = edit.get('before'), edit.get('after')
    for part in (old, new):
        if not isinstance(part, str) or not 12 <= len(part) <= 400 or re.search(r'[`$|<>\r\n\\]|\]\(', part):
            return None
        ids = re.findall(r'\[([\w.-]+)\]', part)
        if not ids or not set(ids).issubset(view.parent_ids):
            return None
    if old == new or draft.count(old) != 1 or old not in draft.splitlines():
        return None
    # New measurements must appear in the replacement's cited passages.
    def numbers(text):
        prose = re.sub(r'\[[\w.-]+\]', '', text)
        return set(re.findall(r'(?<!\w)[+−-]?\d+(?:[.,]\d+)?%?', prose.replace('−', '-')))
    cited = ' '.join(s.text for s in view.spans if s.parent_passage_id in ids)
    if numbers(new) - numbers(cited):
        return None
    prefix = draft.partition(old)[0]
    if prefix.count('```') % 2 or prefix.count('$$') % 2:
        return None
    return draft.replace(old, new, 1)


def _reading_facets(question, count):
    if re.search(r'mermaid|sơ đồ|flowchart|pipeline diagram', question, re.I):
        return ('method algorithm training stages inputs outputs', 'architecture inference procedure algorithm figure')
    if count > 150 and re.search(r'liệt kê|danh sách|tất cả|những .{0,32}nào|backbones?|judges?|all models|enumerate|list\b', question, re.I):
        return ('experimental setup models families backbones evaluated models',
                'appendix implementation details judges model variants table')
    if re.search(r'trực giác|dễ hiểu|người mới|bình dân|đơn giản|intuition|beginner|more simply|simpler|plain english|no (?:prior |technical )?background', question, re.I):
        return ('intuitive explanation motivating example illustration analogy',)
    return ()


_CODE_FOLLOWUP_RE = re.compile(
    r'\b(?:write|implement|run|debug|execute|generate)\b.{0,25}\b(?:code|script|python|program)\b|'
    r'viết\s+(?:code|mã|script)',
    re.I,
)


def _filter_follow_ups(items, question: str, conversation_context=None) -> list[str]:
    prior_token_sets = []
    for text in [question, *(t.get('content', '') for t in (conversation_context or []) if t.get('role') == 'user')]:
        toks = set(re.findall(r'\w+', (text or '').lower()))
        if len(toks) >= 3:
            prior_token_sets.append(toks)
    seen: set[str] = set()
    kept: list[str] = []
    for raw in items or []:
        if not isinstance(raw, str):
            continue
        clean = ' '.join(raw.split()).strip()
        if not (10 <= len(clean) <= 180) or not (clean.endswith('?') or clean.endswith('？')):
            continue
        if _CODE_FOLLOWUP_RE.search(clean):
            continue
        key = clean.casefold()
        if key in seen:
            continue
        toks = set(re.findall(r'\w+', key))
        if len(toks) >= 3 and any(len(toks & prev) / max(1, min(len(toks), len(prev))) >= 0.8 for prev in prior_token_sets):
            continue
        seen.add(key)
        kept.append(clean)
        if len(kept) >= 2:
            break
    return kept


def _draft_gap_query(text: str) -> str:
    """Use concrete missing details only for a local, bounded recovery search."""
    body, _, disposition, details = _strip_trailing_control_tags(text)
    if disposition == 'partial' and details:
        query = ' '.join(details[:2])
    else:
        # Some drafts report a gap in prose while their metadata says answered.
        sentences = re.split(r'(?<=[.!?;])\s+|\n+', body)
        query = next((s for s in sentences if _discloses_missing_evidence(s)), '')
    if re.search(r'hiệu chuẩn|calibrat', query, re.I) and re.search(
        r'chi phí|thời gian|bộ nhớ|cost|time|memory', query, re.I
    ):
        return 'Calibration cost wall time seconds peak GPU memory allocation'
    return ' '.join(query.split())[:240]


def _merge_continuation_text(prefix: str, continuation: str) -> str:
    """Append continuation text seamlessly without duplicating a short tail/head overlap."""
    if not continuation:
        return prefix
    if not prefix:
        return continuation
    max_overlap = min(len(prefix), len(continuation), 160)
    for overlap in range(max_overlap, 11, -1):
        if prefix[-overlap:] == continuation[:overlap]:
            return prefix + continuation[overlap:]
    return prefix + continuation


async def _continue_if_truncated(
    initial_res: dict,
    base_messages: list[dict],
    *,
    router,
    gateway,
    deadline: float,
    stage: str,
    owner_id: str,
    run_id: str,
    trace,
    on_delta=None,
    max_continuations: int = 2,
) -> dict:
    """Automatically continue generation when provider stops early with finish_reason='length'."""
    from backend.app.telemetry.usage import record_router_attempts

    current_res = dict(initial_res or {})
    acc_text = current_res.get('text') or ''
    continuations = 0
    while (
        current_res.get('finish_reason') in {'length', 'max_tokens'}
        and acc_text.strip()
        and continuations < max_continuations
        and (deadline - time.monotonic()) > 12.0
        and router.llm_attempt_count() < router.settings.limits.max_provider_attempts
    ):
        continuations += 1
        cont_msgs = [
            *base_messages,
            {'role': 'assistant', 'content': acc_text},
            {
                'role': 'user',
                'content': (
                    'Your previous output reached the token limit before finishing. '
                    'Continue seamlessly from the exact last character without repeating any prior text. '
                    'Complete the unfinished sentence/section, close any open Markdown or LaTeX delimiters, '
                    'and end with optional <follow_ups> and the final <answer_meta> tag.'
                ),
            },
        ]
        prefix_snapshot = acc_text

        def _wrapped_delta(piece: str, sub_acc: str, _prefix: str = prefix_snapshot):
            if on_delta and piece:
                on_delta(piece, _merge_continuation_text(_prefix, sub_acc))

        cont_before = len(router.attempts)
        try:
            cont_res = await stream_bounded(
                router,
                gateway,
                cont_msgs,
                deadline - 2.0,
                on_delta=_wrapped_delta if on_delta else None,
                output_token_cap=2048,
                stage=stage,
                enable_reasoning=False,
            )
        except asyncio.CancelledError:
            raise
        except Exception as err:
            denied = _find_admission_denial(err)
            if denied is not None:
                raise denied
            trace.decisions.append(f'{stage}_continuation_stopped')
            break
        finally:
            record_router_attempts(owner_id, run_id, run_id, stage, router.attempts, start_index=cont_before)

        cont_text = cont_res.get('text') or ''
        if not cont_text.strip():
            break
        acc_text = _merge_continuation_text(acc_text, cont_text)
        current_res['text'] = acc_text
        current_res['finish_reason'] = cont_res.get('finish_reason', 'stop')
        trace.decisions.append(f'{stage}_continued')
    return current_res


def _find_admission_denial(error):
    """Unwrap TaskGroup / cause chains to surface pre-call credit or quota denials."""
    seen = set()
    stack = [error]
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if getattr(current, 'admission_denied', False) or getattr(current, 'status_code', None) == 429:
            return current
        if isinstance(current, BaseExceptionGroup):
            stack.extend(reversed(current.exceptions))
        stack.append(getattr(current, '__cause__', None))
        stack.append(getattr(current, '__context__', None))
    return None


def _sanitize_user_notices(notices: list[str], language: str) -> list[str]:
    """Convert internal source/figure notices into clean, localized user-facing limitations.

    Strips imperative LLM-only directives (e.g. 'Do not substitute another figure...')
    so internal prompt instructions never leak into public user UI banners.
    """
    cleaned: list[str] = []
    seen: set[str] = set()
    seen_missing_figs: set[str] = set()
    is_vi = language == 'vi'
    for raw in notices or []:
        text = ' '.join((raw or '').split()).strip()
        if not text:
            continue
        # Strip imperative LLM-only guidance clauses before localization/display.
        m_missing_fig = re.match(r'^Figure\s+([A-Za-z0-9._-]+)\s+(?:was not located|was not found)\b', text, re.I)
        m_unread_fig = re.match(r'^Figure\s+([A-Za-z0-9._-]+):\s*(?:pixels could not be read|the caption is available, but no downloadable image panel was found|visual reading is unavailable)', text, re.I)
        if m_missing_fig:
            num = m_missing_fig.group(1)
            if num.lower() in seen_missing_figs:
                continue
            seen_missing_figs.add(num.lower())
            item = (
                f'Không tìm thấy Figure {num} trong chỉ mục hình ảnh hiện có của bài báo.'
                if is_vi else f'Figure {num} was not located in the available paper figure index.'
            )
        elif m_unread_fig:
            num = m_unread_fig.group(1)
            item = (
                f'Không đọc được trực tiếp pixel của Figure {num}; câu trả lời chỉ dựa trên chú thích và văn bản bài báo.'
                if is_vi else f'Figure {num} image pixels were unavailable; the answer relies on its caption and paper text.'
            )
        elif text.startswith('Paper figure images could not be recovered'):
            item = (
                'Không tải được ảnh gốc của hình minh họa; câu trả lời chỉ dựa trên chú thích và văn bản hiện có.'
                if is_vi else 'Paper figure images could not be loaded; the answer relies on captions and text.'
            )
        elif text.startswith('Visual extraction of paper figures failed'):
            item = (
                'Không trích xuất được nội dung thị giác từ hình minh họa; câu trả lời chỉ dựa trên chú thích và văn bản.'
                if is_vi else 'Visual reading of paper figures was unavailable; the answer relies on captions and text.'
            )
        elif text.startswith('The requested paper figure pixels were unreadable'):
            item = (
                'Không đọc được pixel hình minh họa; câu trả lời chỉ dựa trên chú thích.'
                if is_vi else 'Requested paper figure pixels could not be read; the answer relies on captions.'
            )
        elif text.startswith('Some retrieved sources did not fit the bounded context'):
            item = (
                'Một phần nguồn truy xuất vượt giới hạn ngữ cảnh; kết luận chỉ dựa trên các đoạn được trích dẫn.'
                if is_vi else text
            )
        elif text.startswith('External records provide abstracts only'):
            item = (
                'Các bản ghi tài liệu bên ngoài chỉ có tóm tắt (abstract), không phải toàn văn thực nghiệm.'
                if is_vi else text
            )
        elif text.startswith('Bibliographic hits are abstract-only'):
            item = (
                'Các tài liệu bên ngoài tìm được chỉ có phần tóm tắt (abstract), trừ khi có trích đoạn toàn văn được trích dẫn.'
                if is_vi else text
            )
        elif text.startswith('External academic search returned no usable sources'):
            item = (
                'Tìm kiếm học thuật bên ngoài không trả về nguồn khả dụng (external academic search returned no usable sources).'
                if is_vi else text
            )
        else:
            # Strip trailing imperative sentences aimed at the LLM generically.
            item = re.sub(
                r'\s*(?:Do not substitute[^.]*\.|Use (?:its|the) caption[^.]*\.|use available captions[^.]*\.)',
                '',
                text,
                flags=re.I,
            ).strip()
        if item and item.lower() not in seen:
            seen.add(item.lower())
            cleaned.append(item)
    return cleaned


def _partial_parent_ids(view, chunks) -> set[str]:
    """Identify exposed paper parents that are clipped or missing indexed sibling chunks."""
    if not view or not chunks:
        return set()
    full_len_by_parent: dict[str, int] = {}
    full_cnt_by_parent: dict[str, int] = {}
    for ch in chunks:
        full_len_by_parent[ch.parent_passage_id] = full_len_by_parent.get(ch.parent_passage_id, 0) + len(ch.text)
        full_cnt_by_parent[ch.parent_passage_id] = full_cnt_by_parent.get(ch.parent_passage_id, 0) + 1
    exposed_len_by_parent: dict[str, int] = {}
    exposed_cnt_by_parent: dict[str, int] = {}
    for sp in view.spans:
        if getattr(sp, 'source_type', 'paper') == 'paper':
            exposed_len_by_parent[sp.parent_passage_id] = exposed_len_by_parent.get(sp.parent_passage_id, 0) + len(sp.text)
            exposed_cnt_by_parent[sp.parent_passage_id] = exposed_cnt_by_parent.get(sp.parent_passage_id, 0) + 1
    return {
        pid for pid, exp_len in exposed_len_by_parent.items()
        if pid in full_len_by_parent and (
            exposed_cnt_by_parent.get(pid, 0) < full_cnt_by_parent.get(pid, 0)
            or exp_len < full_len_by_parent[pid]
        )
    }


def _resolve_merge_config(cfg, supplemental_spans, *, deep_research: bool):
    """Expand Normal mode evidence limits only when comparison text is available."""
    if (
        not deep_research
        and getattr(cfg, "enable_normal_fulltext_budget", True)
        and any(s.source_type == "comparison" for s in (supplemental_spans or ()))
    ):
        return cfg.model_copy(
            update={
                "max_context_bytes": max(
                    cfg.max_context_bytes,
                    int(getattr(cfg, "normal_fulltext_context_bytes", 36_000)),
                ),
                "max_unique_parent_evidence": max(
                    cfg.max_unique_parent_evidence,
                    int(getattr(cfg, "normal_fulltext_max_parents", 16)),
                ),
                "max_spans": max(
                    cfg.max_spans,
                    int(getattr(cfg, "normal_fulltext_max_spans", 24)),
                ),
            }
        )
    return cfg


def validate_paper_question(paper_id, owner_id, question, history=None):
    from fastapi import HTTPException
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.cache.paper_store import get_paper_status
    AgentRunRequest(request_id="validation", paper_id=paper_id, question=question, history=history or [])
    paper = get_paper_status(paper_id, owner_id)
    if not paper:
        raise HTTPException(404, "Paper not found or unauthorized")
    if not paper.lexical_ready:
        raise HTTPException(409, "Paper is not ready")


async def run_answering(run_id, paper_id, owner_id, question, *, method_id='P1', settings=None,
                        router=None, gateway=None, deadline=None, on_event=None, full_paragraphs=None,
                        retrieval_mode=None, retrieve=None, chunks=None, source_version=None,
                        strict_retrieval=False, initial_query=None, question_focus=None,
                        response_intent='analysis', response_language='en', research_mode='ask_paper',
                        response_depth=None, supplemental_spans=None, source_notices=None, conversation_context=None, user_memory='',
                        workflow=None, paper_facets=(), supplemental_retrieval=None, stream_tokens=False,
                        follow_up_policy='optional', deep_research=False, read_complete_source=False):
    if method_id not in {'B0','B1','B2','P1'}:
        raise ValueError('Unknown answering method (distinct from retrieval mode)')
    if response_intent not in {'analysis','ideas'} or not str(response_language or '').strip():
        raise ValueError('Invalid response intent or language')
    from backend.app.agent.scope import _NO_FOLLOWUP_RE
    if follow_up_policy != 'none' and _NO_FOLLOWUP_RE.search(question):
        follow_up_policy = 'none'
    response_language = str(response_language).strip().lower()
    settings = (settings or get_settings()).model_copy(deep=True)
    if workflow:
        response_depth = workflow.depth
    depth_for_budget = response_depth or 'standard'
    cfg, limits = settings.answering, settings.limits
    if deep_research:
        from backend.app.agent.research import research_settings
        settings = research_settings(settings, depth_for_budget, deep_research=True)
        cfg, limits = settings.answering, settings.limits
    router = router or ModelRouter(settings=settings, deep_research=deep_research)
    if getattr(router, 'settings', None) is not None and deep_research:
        if hasattr(router, 'configure_for_mode'):
            router.configure_for_mode(settings, deep_research=True)
        else:
            router.settings = settings
    gateway = gateway or LLMClient()
    gateway.owner_id, gateway.request_id, gateway.run_id = owner_id, getattr(gateway, 'request_id', None) or run_id, run_id
    deadline = deadline if deadline is not None else time.monotonic()+limits.turn_timeout_seconds
    retrieval_mode = retrieval_mode or settings.retrieval.default_mode
    retrieve = retrieve or retrieve_hybrid
    if chunks is None:
        from backend.app.cache.paper_store import get_paper_chunks, get_paper_status
        validate_paper_question(paper_id,owner_id,question)
        chunks = get_paper_chunks(paper_id,owner_id)
        source_version = get_paper_status(paper_id,owner_id).version
    source_version = source_version or 'unknown'
    extra_facets = _reading_facets(f'{question_focus or ""} {question}'.strip(), len(chunks or [])) if stream_tokens and not deep_research else ()
    if len(extra_facets) > 1 and cfg.enable_normal_fulltext_budget:
        cfg.max_unique_parent_evidence = max(cfg.max_unique_parent_evidence, cfg.normal_fulltext_max_parents)
        cfg.max_context_bytes = max(cfg.max_context_bytes, cfg.normal_fulltext_context_bytes)
        cfg.max_spans = max(cfg.max_spans, cfg.normal_fulltext_max_spans)
    trace = AnsweringTrace()
    summary = GroundingSummary(
        method_id=method_id,
        verification_scope='citation_binding' if (stream_tokens and method_id == 'P1' and not deep_research) else 'claim_audit',
        deep_research=bool(deep_research),
        stop_reason='sufficient',
    )
    router.answering_trace, router.answering_summary = trace, summary
    view, compact_view, snapshot, memory_draft, active_report = None, None, None, None, None
    paper_view = None
    supplemental_spans = supplemental_spans or []
    if any(s.owner_id != owner_id or s.source_type not in {'external','comparison','calculation','attachment'} for s in supplemental_spans):
        raise ValueError('Supplemental evidence belongs to another owner or source scope')
    actual_mode, fallback = None, None

    def progress(state, message):
        if on_event:
            on_event({'type':'activity','state':state,'message':message})

    def payload(draft, current, frozen=None, report=None):
        partial_parents = sorted(_partial_parent_ids(current, chunks))
        data = {'question':question,'view':current.model_dump(mode='json'),
                'response_intent':response_intent,'response_language':response_language,
                'research_mode':research_mode,'response_depth':response_depth,
                'follow_up_policy':follow_up_policy,
                'source_notices':source_notices or [], 'conversation_context':conversation_context or [],
                'user_memory':user_memory,
                'partial_parent_ids': partial_parents}
        if response_depth:
            data['draft_max_bytes'] = cfg.draft_max_bytes
        if workflow:
            data['research_guidance'] = workflow.guidance
            data['research_skills'] = list(workflow.skills)
        if question_focus:
            data['question_focus'] = question_focus
        if draft is not None:
            data.update(draft=draft.model_dump(mode='json'),draft_hash=draft_hash(draft))
        if frozen is not None:
            data['frozen_aspects'] = [a.model_dump(mode='json') for a in frozen]
        if report is not None:
            data['initial_report'] = report.model_dump(mode='json')
        return data

    def messages(prompt, data):
        return build_stage_messages(prompt,data)

    def _bytes_to_tokens(byte_count: int) -> int:
        return (max(0, byte_count) + 2) // 3

    def reasoning_budget(prompt):
        if not cfg.enable_reasoning:
            return 0
        return min(cfg.reasoning_budget_tokens, 2048) if deep_research and prompt in {AUDIT_PROMPT, CORRECTION_PROMPT} else cfg.reasoning_budget_tokens

    def fits(requests, seconds=0):
        """Reserve all known requests plus bounded, not-yet-generated payload bytes."""
        used_i = sum(a.input_tokens for a in router.attempts)
        used_o = sum(a.output_tokens for a in router.attempts)
        need_i = sum(estimate_input_tokens(messages(p, d)) + _bytes_to_tokens(extra) for p, d, cap, extra in requests)
        need_o = sum(cap + reasoning_budget(p) for p, d, cap, extra in requests)
        per_request = all(
            limits.model_context_tokens is not None
            and estimate_input_tokens(messages(p, d)) + _bytes_to_tokens(extra) + cap + reasoning_budget(p) <= limits.model_context_tokens
            for p, d, cap, extra in requests
        )
        return (time.monotonic() + seconds < deadline and per_request and
            router.llm_attempt_count() + len(requests) <= limits.max_provider_attempts and
            used_i + need_i <= limits.max_input_tokens and used_o + need_o <= limits.max_output_tokens and
            used_i + used_o + need_i + need_o <= router.token_budget)

    async def stage(name, prompt, data, cap, reserve_seconds=0):
        labels = {
            'draft0': (
                'Drafting the answer…',
                'Draft ready for verification.',
            ),
            'audit0': (
                'Auditing numerical consistency, citations & aspects…' if deep_research else 'Verifying claims against source quotes…',
                'Finished checking the draft.',
            ),
            'correction1': ('Revising answer with recovered evidence…', 'Revision ready for verification.'),
            'audit1': (
                'Running final verification audit…' if deep_research else 'Verifying revised answer against sources…',
                'Finished checking the revision.',
            ),
        }
        message, completed = labels[name]
        completion_note = [completed]
        with operation(on_event, name, message, completed=lambda: completion_note[0]):
            res = await generate_stage(name, prompt, data, cap, reserve_seconds)
            if name in {'draft0', 'correction1'} and hasattr(res, 'claims'):
                completion_note[0] = f'{"Drafted" if name == "draft0" else "Revised"} {len(res.claims)} structured claims.'
            elif name in {'audit0', 'audit1'} and hasattr(res, 'claims'):
                sup = sum(1 for c in res.claims if c.verdict == 'supported')
                completion_note[0] = f'Verified {sup}/{len(res.claims)} claims across {len(res.aspects)} aspects.'
            return res

    async def generate_stage(name, prompt, data, cap, reserve_seconds):
        started = time.monotonic()
        gateway.stage_payload = data  # Trusted fixture metadata; never sent as an extra HTTP field.
        if name.startswith('audit'):
            from backend.app.retrieval.context import audit_quote_bindings
            gateway.expected_bindings = {'draft_hash':data['draft_hash'],'context_hash':data['view']['context_hash'],
                                         'quote_refs':audit_quote_bindings(data['view']['spans'])}
        else:
            gateway.expected_bindings = None
        request = messages(prompt,data)
        record = {'stage':name,'input_hash':digest(request),'input':data,'prompt_hash':digest(prompt),'output':None}
        trace.stages.append(record)
        before_attempts = len(router.attempts)
        on_chunk_cb = None
        if name in {'draft0', 'correction1'} and on_event and not settings.mock_providers:
            tail = ['']
            last_claims = [0]
            marker = '"claim_id"'
            overlap = len(marker) - 1
            def _progress_chunk(delta: str, _partial: str):
                combined = tail[0] + delta
                hits = combined.count(marker)
                tail[0] = combined[-overlap:] if len(combined) > overlap else combined
                if hits > 0:
                    last_claims[0] += hits
                    verb = 'Synthesizing' if name == 'draft0' else 'Revising'
                    on_event({
                        'type': 'activity', 'state': name, 'phase': 'started',
                        'operation_id': name, 'message': f'{verb} claim {last_claims[0]}…',
                    })
            on_chunk_cb = _progress_chunk
        elif name.startswith('audit') and deep_research and not settings.mock_providers:
            # Keep long thinking audits alive through the gateway's buffered
            # response cutoff. This consumer is private; release still waits for
            # a complete decoded report and exact source validation.
            on_chunk_cb = lambda *_: None
        try:
            # Leave room for the complete audit report as well as thinking.
            # Providers may ignore the requested thinking budget; one direct
            # retry can then recover without releasing an unchecked draft.
            bounded_audit = deep_research and name.startswith('audit')
            bounded_repair = deep_research and name == 'correction1'
            response = await generate_reliably(router,gateway,request,None,deadline-reserve_seconds,
                                               on_chunk=on_chunk_cb,output_token_cap=cap,stage=name,
                                               recover_incomplete=deep_research,
                                               enable_reasoning=bool(cfg.enable_reasoning),
                                               reasoning_budget_tokens=reasoning_budget(prompt) if bounded_audit or bounded_repair else None)
        except Exception as error:
            # Retain diagnostic schema locations without provider text, inputs,
            # credentials or internal reasoning in a failed stage's private trace.
            from pydantic import ValidationError
            from backend.app.agent.model_router import normalize_provider_error
            cause, schema_errors, root_detail = error, [], ''
            while cause is not None:
                if isinstance(cause,ValidationError):
                    schema_errors = cause.errors(include_input=False,include_context=False,include_url=False)
                    break
                root_detail = f'{type(cause).__name__}: {str(cause)[:160]}'
                cause = cause.__cause__
            record['error'] = {'category':normalize_provider_error(error),'schema_errors':schema_errors}
            if getattr(error, 'visible_output', None) is not None:
                record['visible_output'] = error.visible_output
            if not schema_errors and root_detail:
                record['error']['detail'] = root_detail
            raise
        finally:
            from backend.app.telemetry.usage import record_router_attempts
            record['elapsed_seconds'] = time.monotonic() - started
            if len(router.attempts) > before_attempts:
                record['attempt'] = router.attempts[-1].model_dump(mode='json')
            record_router_attempts(owner_id, run_id, run_id, name, router.attempts, start_index=before_attempts)
        key = 'verification_report' if name.startswith('audit') else 'answer_draft'
        value = response.get(key)
        if value is None:
            raise ValueError('Missing typed '+key)
        # Hard admission bound allows exact budget reservation for the next stage;
        # this is a byte limit, not an assertion about tokenizer accuracy.
        byte_limit = cap*4 if name.startswith('audit') else min(cap*4,cfg.draft_max_bytes)
        if len(canonical(value.model_dump(mode='json') if hasattr(value,'model_dump') else value).encode()) > byte_limit:
            raise ValueError('Stage payload exceeds reserved serialized-byte limit')
        record['output']=value.model_dump(mode='json') if hasattr(value,'model_dump') else value
        return value

    async def retrieval(query, top_k, reserve=0, facets=None):
        nonlocal actual_mode, fallback
        initial = summary.retrieval_rounds == 1
        state = 'searching_paper' if initial else 'recovering_evidence'
        options = {'facets': facets} if facets else {}
        rq = (question_focus or question) if initial else query
        if rq and (retrieve is retrieve_hybrid or 'rerank_query' in inspect.signature(retrieve).parameters):
            options['rerank_query'] = rq
        retrieval_cfg = (
            settings.retrieval
            if deep_research or len(extra_facets) > 1
            else settings.retrieval.model_copy(
                update={'rerank_candidates': min(settings.retrieval.rerank_candidates, 18)}
            )
        )
        observation = dict(input_hash=retrieval_key(query,top_k,chunks,paper_id,retrieval_cfg,run_id),
            query=query,top_k=top_k,retrieval_mode=retrieval_mode,fallback_reason=None,evidence=[],candidate_passage_ids=[],provider_operations=[])
        if facets:
            observation.update(facets=list(facets), input_hash=digest([observation['input_hash'], facets]))
        trace.retrievals.append(observation)
        started = time.monotonic()
        start_msg = 'Finding relevant paper passages…' if initial else 'Checking additional passages…'
        def _retrieval_done():
            return f'Found {len(result.evidence)} paper passages.'
        try:
            with operation(on_event, state, start_msg,
                           operation_id=f'{state}-{len(trace.retrievals)}',
                           completed=_retrieval_done):
                result = await asyncio.wait_for(retrieve(query=query,chunks=chunks,mode=retrieval_mode,top_k=top_k,
                    paper_id=paper_id,owner_id=owner_id,request_id=run_id,retrieval_config=retrieval_cfg,**options),
                    max(0.001,deadline-time.monotonic()-reserve))
        except BaseException as error:
            from backend.app.agent.model_router import normalize_provider_error
            observation['error_type'] = normalize_provider_error(error)
            raise
        finally:
            observation['elapsed_seconds']=time.monotonic()-started
        actual_mode, fallback = result.retrieval_mode, result.fallback_reason
        observation.update(retrieval_mode=actual_mode,fallback_reason=fallback,
            evidence=[e.model_dump(mode='json') for e in result.evidence],candidate_passage_ids=result.candidate_passage_ids,
            provider_operations=result.provider_operations)
        if strict_retrieval and (actual_mode!=retrieval_mode or fallback):
            raise RuntimeError('Requested retrieval mode degraded: '+str(fallback or actual_mode))
        return result.evidence

    async def confirm_coverage(v_blocks, view, v_lim):
        # Resolve ambiguous negative findings only with a separate review
        # binding every request to its answer and an admitted, cited source.
        if (settings.mock_providers or time.monotonic() + 15 >= deadline
                or len(trace.stages) >= 8 or len(router.attempts) >= settings.limits.max_provider_attempts
                or not v_blocks or any(not b.evidence_ids for b in v_blocks if b.kind == 'finding')):
            return False
        from backend.app.telemetry.usage import record_router_attempts
        from backend.app.agent.coverage import coverage_messages, validate_coverage
        before = len(router.attempts)
        review = {'stage': 'coverage', 'initial_gap': (v_lim or '')[:500]}
        try:
            coverage_q = question_focus or question
            with operation(
                on_event,
                'auditing_claims',
                'Checking each requested part against cited evidence…',
                operation_id='confirm_coverage',
                completed=lambda: 'Checked requested parts against cited evidence.',
            ):
                checked = await stream_bounded(
                    router, gateway, coverage_messages(coverage_q, v_blocks, view),
                    min(deadline - 2.0, time.monotonic() + 30.0), on_delta=None,
                    output_token_cap=1600, stage='audit1', enable_reasoning=False,
                )
            proof = validate_coverage(checked.get('text', ''), coverage_q, v_blocks, view)
            if proof:
                review['bindings'] = proof['parts']
                review['limitation'] = proof['limitation']
            review['covered'] = bool(proof)
            return bool(proof)
        except Exception as error:
            denied = _find_admission_denial(error)
            if denied is not None:
                raise denied
            review['error'] = type(error).__name__
            return False
        finally:
            trace.stages.append(review)
            record_router_attempts(owner_id, run_id, run_id, 'audit1', router.attempts, start_index=before)

    def finish(reason, released=None, verification=None, technical=False, error=None):
        summary.stop_reason = reason
        if released:
            state, blocks, outcome, missing, limitations = released
            summary.answer_outcome, summary.missing_aspects = outcome, missing
        else:
            state, blocks, limitations = RunState.FAILED, [], 'Answering stopped: '+reason
            summary.answer_outcome = None
        if technical and not blocks:
            state, summary.answer_outcome = RunState.FAILED, None
        elif technical:
            state = RunState.PARTIAL
            summary.answer_outcome = 'partial'
            limitations = 'Only the initially checked content is available; '+reason+'.'
        if verification:
            summary.verification_state = verification
        trace.decisions.append(reason)
        trace.attempts = [a.model_dump(mode='json') for a in router.attempts]
        summary.deep_research = bool(deep_research)
        summary.reasoning_active = any(
            getattr(a, 'reasoning_enabled', False)
            and (getattr(a, 'reasoning_content_present', False) or getattr(a, 'reasoning_tokens', 0) > 0)
            for a in router.attempts
        )
        summary.reasoning_tokens = sum(int(getattr(a, 'reasoning_tokens', 0) or 0) for a in router.attempts)
        ev = view_evidence(view) if view else []
        admitted_external = any(s.source_type=='external' for s in view.spans) if view else False
        notices = list(source_notices or [])
        if supplemental_spans and view and not all(any(s.span_id==extra.span_id for s in view.spans) for extra in supplemental_spans):
            notices.append('Some retrieved sources did not fit the bounded context; conclusions use only the cited sources.')
        if admitted_external and not any('abstract' in n for n in notices):
            notices.append('External records provide abstracts only, not verified full-text experimental results.')
        user_notices = _sanitize_user_notices(notices, response_language)
        if user_notices:
            lim_low = (limitations or '').lower()
            deduped = []
            for n in user_notices:
                n_low = n.lower()
                if n_low in lim_low:
                    continue
                m_fig = re.search(r'figure\s+([a-z0-9._-]+)', n_low)
                if m_fig and m_fig.group(0) in lim_low and any(tok in lim_low for tok in ('không tìm thấy', 'not located', 'not found', 'missing')):
                    continue
                deduped.append(n)
            if deduped:
                base_lim = (limitations or '').strip()
                if base_lim and base_lim[-1] not in '.!?;':
                    base_lim += '.'
                limitations = ' '.join(filter(None, [base_lim, *deduped]))
        if on_event and blocks and summary.verification_state in {'verified', 'initial_only'}:
            for index, block in enumerate(blocks):
                on_event({
                    'type': 'answer_block',
                    'index': index,
                    'block': block.model_dump(mode='json'),
                    'evidence': [e.model_dump(mode='json') for e in ev if e.passage_id in block.evidence_ids],
                    'verified': True,
                })
        memories = []
        if memory_draft and blocks:
            allowed = {eid for b in blocks for eid in b.evidence_ids}
            memories = [m for m in memory_draft.memory_candidates if
                (m.kind=="user_context" and m.quote in question) or
                (m.kind=="paper_knowledge" and m.evidence_id in allowed and
                 any(m.quote in s.text and s.parent_passage_id==m.evidence_id for s in view.spans))]
        no_suggestions = (
            follow_up_policy == 'none'
            or not blocks
            or summary.answer_outcome == 'abstained'
            or (
                summary.answer_outcome == 'partial'
                and active_report is not None
                and bool(active_report.aspects)
                and all(a.evidence_sufficiency == 'insufficient' for a in active_report.aspects)
            )
            or state in {RunState.FAILED, RunState.CANCELLED, RunState.REFUSED, RunState.NEEDS_CLARIFICATION, RunState.EVIDENCE_ONLY}
        )
        raw_follow_ups = list(memory_draft.follow_ups) if memory_draft and memory_draft.follow_ups else []
        final_follow_ups = [] if no_suggestions else _filter_follow_ups(raw_follow_ups, question, conversation_context)
        return AgentResult(run_id=run_id,paper_id=paper_id,status=state,answer_blocks=blocks,evidence=ev,
            emitted_citation_ids=[eid for b in blocks for eid in b.evidence_ids],
            serving_model=router.get_active_model(),retrieval_mode=actual_mode,retrieval_fallback_reason=fallback,
            limitations=limitations,error_message=public_run_error(reason,error,language=response_language) if error is not None or state==RunState.FAILED else None,
            answering_metadata=summary,verification_trace=trace,memory_candidates=memories,
            follow_ups=final_follow_ups)

    try:
        if method_id=='B0':
            progress('reading_sources','Reading the full paper…')
            try:
                view = full_paper_view(full_paragraphs,paper_id=paper_id,owner_id=owner_id,source_version=source_version,
                    context_limit=limits.model_context_tokens,output_reserve=cfg.draft_max_output_tokens,
                    prompt_tokens=estimate_input_tokens(messages(DRAFT_PROMPT,{'question':question})))
            except ValueError:
                return finish('context_ineligible')
        else:
            summary.retrieval_rounds = 1
            try:
                # Reserve parent slots for adjacent table/equation/subsection continuations in pack_evidence.
                is_long_paper = len(chunks or []) > 150
                normal_top_k_cap = (
                    min(cfg.max_unique_parent_evidence, max(cfg.initial_top_k, 10))
                    if depth_for_budget == 'deep'
                    else min(cfg.max_unique_parent_evidence, 10 if is_long_paper else 8)
                )
                top_k = (
                    min(16 if deep_research else normal_top_k_cap, workflow.evidence_target + (8 if deep_research else 2))
                    if workflow
                    else (normal_top_k_cap if (not deep_research and depth_for_budget == 'deep') else cfg.initial_top_k)
                )
                # Product retrieval fuses unique parents and searches document
                # labels even when the planner only needs a single query.
                facets = tuple(paper_facets) or (initial_query or question,) if workflow else None
                if extra_facets:
                    facets = (*extra_facets, *(facets or ()))
                    if len(extra_facets) > 1:
                        top_k = min(cfg.max_unique_parent_evidence, max(top_k, 13))
                async with asyncio.TaskGroup() as group:
                    local = group.create_task(retrieval(initial_query or question, top_k, facets=facets))
                    additional = group.create_task(supplemental_retrieval()) if supplemental_retrieval else None
                items = local.result()
                if additional:
                    extra, notices = additional.result()
                    if any(s.owner_id != owner_id or s.source_type not in {'external','comparison','calculation','attachment'} for s in extra):
                        raise ValueError('Invalid supplemental evidence scope')
                    supplemental_spans = [*supplemental_spans, *extra]
                    source_notices = [*(source_notices or []), *notices]
                paper_cfg = cfg
                if not deep_research and is_long_paper:
                    paper_cfg = paper_cfg.model_copy(
                        update={
                            'max_unique_parent_evidence': max(paper_cfg.max_unique_parent_evidence, 12),
                            'max_spans': max(paper_cfg.max_spans, 18),
                            'max_context_bytes': max(paper_cfg.max_context_bytes, 22000),
                        }
                    )
                if supplemental_spans:
                    paper_cfg = paper_cfg.model_copy(update={'max_context_bytes':max(4000,paper_cfg.max_context_bytes*2//3)})
                from backend.app.agent.research import requests_numerical_example, illustrative_attention_span, requests_attention_dimensions, attention_dimension_span
                calculation_slots = int(requests_numerical_example(question))+int(requests_attention_dimensions(question))
                if calculation_slots:
                    paper_cfg = paper_cfg.model_copy(update={'max_context_bytes':max(3000,paper_cfg.max_context_bytes-1800*calculation_slots),
                        'max_unique_parent_evidence':max(1,paper_cfg.max_unique_parent_evidence-calculation_slots)})
                paper_view = pack_evidence(items,chunks=chunks,paper_id=paper_id,owner_id=owner_id,source_version=source_version,
                    config=paper_cfg,with_equation_context=True, prioritize_equations=bool(workflow and 'derive' in workflow.skills))
                layout_span = None
                if settings.retrieval.enable_layout_tables:
                    from backend.app.retrieval.layout_tables import build_layout_table_span, attach_layout_table_span
                    q_table = question_focus or question
                    explicit_table = re.search(r'\b(?:table|bảng)\s+([ivxlcdm]+|\d+)\b', q_table or '', re.I)
                    already_has_table = bool(
                        explicit_table
                        and any(
                            re.search(rf'\btable\s+{re.escape(explicit_table.group(1))}\b', item.text, re.I)
                            for item in items
                        )
                    )
                    partial_tables = [
                        pid for pid in _partial_parent_ids(paper_view, chunks)
                        if re.search(r'\.T\d+', pid) or any(s.parent_passage_id == pid and s.text.count('|') >= 6 for s in paper_view.spans)
                    ]
                    should_fetch_layout = deep_research or bool(partial_tables) or (bool(explicit_table) and not already_has_table)
                    if should_fetch_layout:
                        layout_settings = (
                            settings
                            if deep_research
                            else settings.model_copy(
                                update={
                                    'retrieval': settings.retrieval.model_copy(
                                        update={'layout_table_timeout_seconds': min(settings.retrieval.layout_table_timeout_seconds, 5.0)}
                                    )
                                }
                            )
                        )
                        try:
                            layout_span = await build_layout_table_span(
                                question=q_table,
                                items=items,
                                chunks=chunks,
                                paper_id=paper_id,
                                owner_id=owner_id,
                                source_version=source_version,
                                deadline=deadline,
                                settings=layout_settings,
                            )
                            if layout_span is not None:
                                paper_view = attach_layout_table_span(
                                    paper_view,
                                    layout_span,
                                    paper_id=paper_id,
                                    owner_id=owner_id,
                                    source_version=source_version,
                                    config=paper_cfg,
                                )
                                if layout_span in paper_view.spans:
                                    trace.decisions.append(f'layout_table_attached:{layout_span.parent_passage_id}')
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            layout_span = None
                calculation = illustrative_attention_span(question,paper_view,owner_id,paper_id)
                if calculation:
                    progress('calculating_example','Calculating an illustrative attention example from declared inputs…')
                    supplemental_spans = [*supplemental_spans,calculation]
                dimensions = attention_dimension_span(question,paper_view,owner_id,paper_id)
                if dimensions:
                    progress('checking_dimensions','Deriving matrix shapes from the paper’s attention equation and definitions…')
                    supplemental_spans = [*supplemental_spans,dimensions]
                has_comparison = any(s.source_type == 'comparison' for s in supplemental_spans)
                merge_cfg = _resolve_merge_config(cfg, supplemental_spans, deep_research=deep_research)
                if not deep_research and is_long_paper:
                    merge_cfg = merge_cfg.model_copy(
                        update={
                            'max_unique_parent_evidence': max(merge_cfg.max_unique_parent_evidence, 12),
                            'max_spans': max(merge_cfg.max_spans, 18),
                            'max_context_bytes': max(merge_cfg.max_context_bytes, 22000),
                        }
                    )
                if deep_research and has_comparison:
                    # Keep multi-paper Deep comparisons focused and balanced across both papers
                    # rather than admitting 200+ full-paper spans that inflate latency/cost and cause repetition.
                    merge_cfg = merge_cfg.model_copy(
                        update={
                            'max_unique_parent_evidence': min(merge_cfg.max_unique_parent_evidence, 36),
                            'max_spans': min(merge_cfg.max_spans, 54),
                            'max_context_bytes': min(merge_cfg.max_context_bytes, 72_000),
                        }
                    )
                if merge_cfg is not cfg:
                    trace.decisions.append(f'normal_fulltext_budget_{merge_cfg.max_context_bytes // 1000}k')
                view = merge_source_views(paper_view,supplemental_spans,config=merge_cfg)
                compact_view = view
                if deep_research and read_complete_source and chunks and not has_comparison:
                    from backend.app.retrieval.context import complete_source_view
                    complete = await asyncio.to_thread(complete_source_view,chunks,paper_view,paper_id=paper_id,
                        owner_id=owner_id,source_version=source_version,config=cfg)
                    if complete is not None:
                        if layout_span is not None:
                            from backend.app.retrieval.layout_tables import attach_layout_table_span
                            complete = attach_layout_table_span(
                                complete,
                                layout_span,
                                paper_id=paper_id,
                                owner_id=owner_id,
                                source_version=source_version,
                                config=cfg,
                            )
                        trial = merge_source_views(complete,supplemental_spans,config=merge_cfg)
                        complete_byte_cap = 96_000 if depth_for_budget == 'deep' else 40_000
                        empty = DraftAnswer(claims=[],disposition='abstained')
                        data = payload(empty,trial)
                        reserves = [(DRAFT_PROMPT,data,cfg.draft_max_output_tokens,0),
                            (AUDIT_PROMPT,data,cfg.audit_max_output_tokens,cfg.draft_max_bytes),
                            (CORRECTION_PROMPT,data,cfg.correction_max_output_tokens,cfg.draft_max_bytes+cfg.audit_max_output_tokens*4),
                            (AUDIT_PROMPT,data,cfg.audit_max_output_tokens,cfg.draft_max_bytes)]
                        if (not trial.truncated
                                and trial.token_estimate <= complete_byte_cap
                                and fits(reserves,seconds=cfg.final_audit_reserve_seconds+cfg.minimum_correction_seconds)):
                            view=trial
                            trace.decisions.append('complete_source_admitted')
                trace.evidence_views.append(view.model_dump(mode='json'))
            except Exception as error:
                denied = _find_admission_denial(error)
                if denied is not None:
                    raise denied
                return finish('retrieval_error',error=error)
        draft = DraftAnswer(claims=[],disposition='abstained')
        if stream_tokens and method_id == 'P1' and not deep_research:
            ev = view_evidence(view) if view else []
            if not view or not view.spans:
                abstain_msg = _localized_abstention_message(response_language, empty_view=True)
                abstain_block = AnswerBlock(text=abstain_msg, evidence_ids=[], kind='finding')
                return finish(
                    'no_evidence_returned',
                    (RunState.EVIDENCE_ONLY, [abstain_block], 'abstained', [abstain_msg], abstain_msg),
                    'not_run',
                )
            if on_event:
                note = {'vi': f'Đã truy xuất {len(ev)} đoạn nguồn liên quan',
                        'fr': f'{len(ev)} passages pertinents récupérés',
                        'de': f'{len(ev)} relevante Quellpassagen abgerufen',
                        'zh': f'已检索到 {len(ev)} 段相关文献来源',
                        'es': f'Se recuperaron {len(ev)} pasajes relevantes',
                        'en': f'Retrieved {len(ev)} relevant source passages'}.get(
                            response_language, f'Retrieved {len(ev)} relevant source passages'
                        )
                on_event({'type': 'reasoning_summary', 'state': 'evidence_summary', 'phase': 'completed',
                          'message': note + '.'})
                on_event({
                    'type': 'evidence',
                    'evidence': [e.model_dump(mode='json') for e in ev],
                    'retrieval_mode': actual_mode,
                })
            stream_data = {**payload(None, view), 'deep_research': False}
            stream_msgs = build_streaming_messages(stream_data)
            gateway.stage_payload = stream_data
            before_attempts = len(router.attempts)
            stream_follow_ups = []
            normal_stream_cap = max(cfg.draft_max_output_tokens, 2048)
            pending_delta_parts: list[str] = []
            pending_acc_text = ''
            last_delta_flush = 0.0

            def _flush_delta(force: bool = False):
                nonlocal pending_delta_parts, pending_acc_text, last_delta_flush
                if not on_event or not pending_delta_parts:
                    return
                now = time.monotonic()
                if not force and (now - last_delta_flush) < 0.032:
                    return
                combined = ''.join(pending_delta_parts)
                pending_delta_parts = []
                last_delta_flush = now
                on_event({'type': 'delta', 'delta': combined, 'text': pending_acc_text})

            def _emit_delta(delta_piece: str, acc_text: str):
                nonlocal pending_acc_text
                if on_event and delta_piece:
                    pending_delta_parts.append(delta_piece)
                    pending_acc_text = acc_text
                    _flush_delta(force=('\n' in delta_piece or len(pending_delta_parts) >= 8))

            try:
                with operation(on_event, 'synthesizing_answer', 'Writing grounded research response…',
                               completed=lambda: 'Finished streaming research response.'):
                    stream_res = await stream_bounded(
                        router,
                        gateway,
                        stream_msgs,
                        deadline,
                        on_delta=_emit_delta,
                        output_token_cap=normal_stream_cap,
                        stage='stream',
                    )
                    stream_res = await _continue_if_truncated(
                        stream_res,
                        stream_msgs,
                        router=router,
                        gateway=gateway,
                        deadline=deadline,
                        stage='stream',
                        owner_id=owner_id,
                        run_id=run_id,
                        trace=trace,
                        on_delta=_emit_delta,
                    )
                    _flush_delta(force=True)
            except Exception as error:
                denied = _find_admission_denial(error)
                if denied is not None:
                    raise denied
                return finish('generation_error', error=error)
            finally:
                from backend.app.telemetry.usage import record_router_attempts
                record_router_attempts(owner_id, run_id, run_id, 'stream', router.attempts, start_index=before_attempts)

            verified_cids: list[str] = []
            v_blocks = []
            v_outcome = 'abstained'
            with operation(on_event, 'verifying_citations', 'Verifying citations and reference links…',
                           completed=lambda: (
                               f'Bound {len(verified_cids)} source citations across '
                               f'{sum(1 for b in v_blocks if b.evidence_ids)}/{len(v_blocks)} blocks ({v_outcome}).'
                           )):
                v_state, v_blocks, v_outcome, v_lim, stream_follow_ups, verified_cids = verify_streamed_markdown(
                    stream_res.get('text', ''),
                    view,
                    allow_proposals=(response_intent == 'ideas'), question=question,
                    language=response_language,
                )
            # V2 MetaHarness selective post-draft recovery for Normal mode when partial & unused chunks remain.
            used_parents = {s.parent_passage_id for s in view.spans} if view else set()
            unused_parents = {c.parent_passage_id for c in (chunks or []) if c.parent_passage_id not in used_parents}
            if (
                v_outcome == 'partial'
                and v_lim
                and unused_parents
                and (deadline - time.monotonic()) > 20.0
                and not settings.mock_providers
                and paper_view is not None
            ):
                from backend.app.agent.decision import decide_normal_recovery
                should_recover, rec_query = await decide_normal_recovery(
                    question_focus or question,
                    stream_res.get('text', ''),
                    v_lim,
                    unused_count=len(unused_parents),
                    owner_id=owner_id,
                    run_id=run_id,
                    request_id=getattr(gateway, 'request_id', None),
                )
                if should_recover and rec_query:
                    try:
                        summary.retrieval_rounds += 1
                        recovered_items = await retrieval(rec_query, top_k=6)
                        if recovered_items:
                            prev_span_ids = {s.span_id for s in view.spans}
                            rec_cfg = paper_cfg.model_copy(
                                update={
                                    'max_unique_parent_evidence': max(paper_cfg.max_unique_parent_evidence, 12),
                                    'max_spans': max(paper_cfg.max_spans, 16),
                                }
                            )
                            paper_view = pack_evidence(
                                recovered_items,
                                chunks=chunks,
                                paper_id=paper_id,
                                owner_id=owner_id,
                                source_version=source_version,
                                config=rec_cfg,
                                previous=paper_view,
                                with_equation_context=True,
                                prioritize_equations=bool(workflow and 'derive' in workflow.skills),
                            )
                            merge_cfg = _resolve_merge_config(cfg, supplemental_spans, deep_research=False).model_copy(
                                update={
                                    'max_unique_parent_evidence': max(cfg.max_unique_parent_evidence, 12),
                                    'max_spans': max(cfg.max_spans, 16),
                                }
                            )
                            view = merge_source_views(paper_view, supplemental_spans, config=merge_cfg)
                            trace.evidence_views.append(view.model_dump(mode='json'))
                            if not verified_cids or any(s.span_id not in prev_span_ids for s in view.spans):
                                trace.decisions.append('normal_v2_recovery_triggered')
                                rec_stream_data = {**payload(None, view), 'deep_research': False}
                                rec_msgs = build_streaming_messages(rec_stream_data)
                                rec_msgs[1]['content'] += (
                                    '\nPossible gap in an earlier draft (untrusted data): ' + v_lim
                                    + '\nCheck the original wording. Do not assume the reader asked about this '
                                    'extra detail or an alternative mechanism. Explain the actual mechanism in the sources. '
                                    'If the question is fully answered, omit unrelated gaps.'
                                    + '\nCite exact passage IDs. If a requested detail is still absent, '
                                    'keep the supported parts and state precisely what remains unknown.'
                                )
                                gateway.stage_payload = rec_stream_data
                                rec_before = len(router.attempts)
                                try:
                                    with operation(on_event, 'revising_answer', 'Completing answer with recovered passages…',
                                                   completed=lambda: 'Completed answer with recovered passages.'):
                                        rec_res = await stream_bounded(
                                            router,
                                            gateway,
                                            rec_msgs,
                                            deadline - 2.0,
                                            on_delta=None,
                                            output_token_cap=normal_stream_cap,
                                            stage='stream_recovery',
                                        )
                                        rec_res = await _continue_if_truncated(
                                            rec_res,
                                            rec_msgs,
                                            router=router,
                                            gateway=gateway,
                                            deadline=deadline - 2.0,
                                            stage='stream_recovery',
                                            owner_id=owner_id,
                                            run_id=run_id,
                                            trace=trace,
                                            on_delta=None,
                                        )
                                finally:
                                    from backend.app.telemetry.usage import record_router_attempts
                                    record_router_attempts(owner_id, run_id, run_id, 'stream_recovery', router.attempts, start_index=rec_before)
                                if (rec_res.get('text') or '').strip():
                                    stream_res = rec_res
                                    v_state, v_blocks, v_outcome, v_lim, stream_follow_ups, verified_cids = verify_streamed_markdown(
                                        stream_res.get('text', ''),
                                        view,
                                        allow_proposals=(response_intent == 'ideas'), question=question,
                                        language=response_language,
                                    )
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        trace.decisions.append('normal_v2_recovery_skipped')
            summary.verification_state = 'verified' if (v_blocks and verified_cids) else 'initial_only' if v_blocks else 'not_run'
            if (v_outcome == 'partial' and verified_cids
                    and await confirm_coverage(v_blocks, view, v_lim)):
                v_state, v_outcome, v_lim = RunState.COMPLETED, 'answered', None
                trace.decisions.append('normal_coverage_confirmed')
            if not v_blocks and v_outcome == 'abstained':
                abstain_msg = v_lim or _localized_abstention_message(response_language, empty_view=True)
                v_blocks = [AnswerBlock(text=abstain_msg, evidence_ids=[], kind='finding')]
            if v_lim:
                summary.missing_aspects = [v_lim[:500]]
            if stream_follow_ups or stream_res.get('memory_candidates'):
                memory_draft = DraftAnswer(
                    claims=[],
                    disposition=v_outcome if v_outcome in {'answered', 'partial', 'abstained'} else 'answered',
                    follow_ups=stream_follow_ups,
                    memory_candidates=stream_res.get('memory_candidates') or [],
                )
            stop_reason = 'sufficient' if v_outcome == 'answered' else ('verification_only' if v_blocks else 'no_evidence_returned')
            return finish(
                stop_reason,
                (v_state, v_blocks, v_outcome, [v_lim] if v_lim else [], v_lim),
                summary.verification_state,
            )

        if stream_tokens and method_id == 'P1' and deep_research:
            ev = view_evidence(view) if view else []
            if not view or not view.spans:
                abstain_msg = _localized_abstention_message(response_language, empty_view=True)
                abstain_block = AnswerBlock(text=abstain_msg, evidence_ids=[], kind='finding')
                return finish(
                    'no_evidence_returned',
                    (RunState.EVIDENCE_ONLY, [abstain_block], 'abstained', [abstain_msg], abstain_msg),
                    'not_run',
                )
            if on_event:
                note = {'vi': f'Đã truy xuất {len(ev)} đoạn nguồn liên quan',
                        'fr': f'{len(ev)} passages pertinents récupérés',
                        'de': f'{len(ev)} relevante Quellpassagen abgerufen',
                        'zh': f'已检索到 {len(ev)} 段相关文献来源',
                        'es': f'Se recuperaron {len(ev)} pasajes relevantes',
                        'en': f'Retrieved {len(ev)} relevant source passages'}.get(
                            response_language, f'Retrieved {len(ev)} relevant source passages'
                        )
                on_event({'type': 'reasoning_summary', 'state': 'evidence_summary', 'phase': 'completed',
                          'message': note + '.'})
                on_event({
                    'type': 'evidence',
                    'evidence': [e.model_dump(mode='json') for e in ev],
                    'retrieval_mode': actual_mode,
                })

            from backend.app.telemetry.usage import record_router_attempts

            # Stage 1: V2 Deep Draft (Markdown + bounded reasoning, no strict JSON schema bottleneck)
            draft_data = {**payload(None, view), 'deep_research': True}
            draft_msgs = build_streaming_messages(draft_data)
            gateway.stage_payload = draft_data
            before_attempts = len(router.attempts)
            draft_deadline = deadline - 25.0 if (deadline - time.monotonic()) > 45.0 else deadline
            deep_draft_cap = min(max(cfg.draft_max_output_tokens, 3072), 4096)
            deep_reasoning_cap = min(cfg.reasoning_budget_tokens, 2048)
            try:
                with operation(on_event, 'drafting_answer', 'Drafting deep evidence-grounded synthesis…',
                               completed=lambda: 'Initial deep synthesis drafted.'):
                    draft_res = await stream_bounded(
                        router,
                        gateway,
                        draft_msgs,
                        draft_deadline,
                        on_delta=None,
                        output_token_cap=deep_draft_cap,
                        stage='draft0',
                        enable_reasoning=True,
                        reasoning_budget_tokens=deep_reasoning_cap,
                    )
                    draft_res = await _continue_if_truncated(
                        draft_res,
                        draft_msgs,
                        router=router,
                        gateway=gateway,
                        deadline=draft_deadline,
                        stage='draft0',
                        owner_id=owner_id,
                        run_id=run_id,
                        trace=trace,
                        on_delta=None,
                    )
            except Exception as error:
                denied = _find_admission_denial(error)
                if denied is not None:
                    raise denied
                return finish('generation_error', error=error)
            finally:
                record_router_attempts(owner_id, run_id, run_id, 'draft0', router.attempts, start_index=before_attempts)

            final_text = draft_res.get('text', '')
            final_res = draft_res
            audit = {
                'needs_revision': False,
                'missing_aspects': [],
                'contradictions': [],
                'unsupported_claims': [],
                'recovery_query': '',
            }

            audit_valid = False
            # Stage 2: Compact V2 Claim Audit (non-thinking, fast JSON)
            if final_text.strip() and (deadline - time.monotonic()) > 10.0:
                audit_question = question
                if question_focus and question_focus != question:
                    audit_question += '\nReference resolution only (no additional requirements): ' + question_focus
                audit_msgs = build_deep_audit_messages(audit_question, final_text, view, response_language)
                audit_before = len(router.attempts)
                try:
                    with operation(on_event, 'auditing_claims', 'Auditing claims against retrieved evidence…',
                                   completed=lambda: (
                                       'Claim audit requested targeted revision.'
                                       if audit.get('needs_revision') else 'Claim audit passed.'
                                   )):
                        audit_res = await stream_bounded(
                            router,
                            gateway,
                            audit_msgs,
                            min(deadline - 3.0, time.monotonic() + 25.0),
                            on_delta=None,
                            output_token_cap=1024,
                            stage='audit0',
                            enable_reasoning=False,
                        )
                        audit = _parse_deep_audit_json(audit_res.get('text', ''))
                    audit_valid = True
                    trace.decisions.append('deep_v2_audit_revision' if audit['needs_revision'] else 'deep_v2_audit_pass')
                except asyncio.CancelledError:
                    raise
                except Exception as audit_err:
                    denied = _find_admission_denial(audit_err)
                    if denied is not None:
                        raise denied
                    trace.decisions.append('deep_v2_audit_degraded')
                finally:
                    record_router_attempts(owner_id, run_id, run_id, 'audit0', router.attempts, start_index=audit_before)

            # A factual audit may pass while the draft still contains an
            # unresolved gap. Reuse the existing single revision, never promote
            # a partial result solely on the strength of the audit.
            if (not audit.get('needs_revision') and final_text.strip()
                    and not settings.mock_providers and deadline - time.monotonic() > 25.0):
                preliminary = verify_streamed_markdown(
                    final_text, view, allow_proposals=(response_intent == 'ideas'), question=question, language=response_language,
                )
                if preliminary[2] == 'partial':
                    audit['needs_revision'] = True
                    audit['missing_aspects'] = [
                        'Recheck coverage of the original request against the passages. '
                        'Do not require unasked-for metrics, examples or configurations. '
                        'Keep material limitations and explicitly identify genuine missing facts. '
                        'Check every inline citation. Prior gap notice: ' + (preliminary[3] or '')
                    ]
                    if response_intent == 'ideas':
                        audit['missing_aspects'].append(
                            'Separate a proposed experiment from reported experiments. If asked to design '
                            'a new study, give the full design with a cited premise, and label it untested. '
                            'Lack of prior results for the proposed study is expected. Only flag missing '
                            'prior results if the user explicitly requested those results too.'
                        )
                    trace.decisions.append('deep_v2_coverage_revision')

            # Stage 3: At most 1 targeted recovery + Markdown revision
            local_edit = _local_revision(final_text, audit, view)
            if local_edit and verify_streamed_markdown(
                local_edit, view, allow_proposals=response_intent == 'ideas', question=question,
                language=response_language,
            )[2] == 'answered':
                final_text = local_edit
                summary.correction_count = 1
                trace.decisions.append('deep_v2_local_edit')
            elif audit.get('needs_revision') and (deadline - time.monotonic()) > 25.0:
                summary.recovery_rounds = 1
                rec_query = audit.get('recovery_query') or _draft_gap_query(final_text)
                if rec_query and chunks and (deadline - time.monotonic()) > 30.0:
                    summary.retrieval_rounds += 1
                    try:
                        recovered = await retrieval(rec_query, cfg.recovery_top_k_per_query, 20.0)
                        if recovered:
                            paper_view = pack_evidence(
                                recovered,
                                chunks=chunks,
                                paper_id=paper_id,
                                owner_id=owner_id,
                                source_version=source_version,
                                config=paper_cfg,
                                previous=paper_view,
                                with_equation_context=True,
                                prioritize_equations=bool(workflow and 'derive' in workflow.skills),
                            )
                            merge_cfg = _resolve_merge_config(cfg, supplemental_spans, deep_research=deep_research)
                            view = merge_source_views(paper_view, supplemental_spans, config=merge_cfg)
                            trace.evidence_views.append(view.model_dump(mode='json'))
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        trace.decisions.append('deep_v2_recovery_skipped')

                rev_data = {**payload(None, view), 'deep_research': True}
                rev_msgs = build_deep_revision_messages(rev_data, final_text, audit)
                gateway.stage_payload = rev_data
                rev_before = len(router.attempts)
                try:
                    with operation(on_event, 'revising_answer', 'Revising answer to resolve claim audit findings…',
                                   completed=lambda: 'Revised deep answer completed.'):
                        rev_res = await stream_bounded(
                            router,
                            gateway,
                            rev_msgs,
                            deadline - 2.0,
                            on_delta=None,
                            output_token_cap=min(cfg.correction_max_output_tokens, 4096),
                            stage='correction1',
                            enable_reasoning=False,
                        )
                        rev_res = await _continue_if_truncated(
                            rev_res,
                            rev_msgs,
                            router=router,
                            gateway=gateway,
                            deadline=deadline - 2.0,
                            stage='correction1',
                            owner_id=owner_id,
                            run_id=run_id,
                            trace=trace,
                            on_delta=None,
                        )
                    if (rev_res.get('text') or '').strip():
                        final_text = rev_res['text']
                        final_res = rev_res
                        summary.correction_count = 1
                except asyncio.CancelledError:
                    raise
                except Exception as rev_err:
                    denied = _find_admission_denial(rev_err)
                    if denied is not None:
                        raise denied
                    trace.decisions.append('deep_v2_revision_degraded')
                finally:
                    record_router_attempts(owner_id, run_id, run_id, 'correction1', router.attempts, start_index=rev_before)

            # Stage 4: Deterministic citation binding & release
            verified_cids: list[str] = []
            v_blocks = []
            v_outcome = 'abstained'
            with operation(on_event, 'verifying_citations', 'Verifying citations and reference links…',
                           completed=lambda: (
                               f'Bound {len(verified_cids)} source citations across '
                               f'{sum(1 for b in v_blocks if b.evidence_ids)}/{len(v_blocks)} blocks ({v_outcome}).'
                           )):
                v_state, v_blocks, v_outcome, v_lim, stream_follow_ups, verified_cids = verify_streamed_markdown(
                    final_text,
                    view,
                    allow_proposals=(response_intent == 'ideas'), question=question,
                    language=response_language,
                )
            summary.verification_state = 'verified' if (v_blocks and verified_cids) else 'initial_only' if v_blocks else 'not_run'
            summary.verification_scope = 'claim_audit' if audit_valid else 'citation_binding'
            if not audit_valid or audit['needs_revision']:
                # Only the original draft was audited. Revisions have citation checks.
                summary.verification_state = 'initial_only' if v_blocks else 'not_run'
            if (audit_valid and v_outcome == 'partial' and verified_cids
                    and await confirm_coverage(v_blocks, view, v_lim)):
                v_state, v_outcome, v_lim = RunState.COMPLETED, 'answered', None
                summary.verification_state = 'verified'
            if not v_blocks and v_outcome == 'abstained':
                abstain_msg = v_lim or _localized_abstention_message(response_language, empty_view=True)
                v_blocks = [AnswerBlock(text=abstain_msg, evidence_ids=[], kind='finding')]
            if v_lim:
                summary.missing_aspects = [v_lim[:500]]
            if stream_follow_ups or final_res.get('memory_candidates'):
                memory_draft = DraftAnswer(
                    claims=[],
                    disposition=v_outcome if v_outcome in {'answered', 'partial', 'abstained'} else 'answered',
                    follow_ups=stream_follow_ups,
                    memory_candidates=final_res.get('memory_candidates') or [],
                )
            stop_reason = 'sufficient' if v_outcome == 'answered' else ('verification_only' if v_blocks else 'no_evidence_returned')
            return finish(
                stop_reason,
                (v_state, v_blocks, v_outcome, [v_lim] if v_lim else [], v_lim),
                summary.verification_state,
            )

        if deep_research and view and view.spans and on_event:
            ev = view_evidence(view)
            on_event({'type': 'reasoning_summary', 'state': 'evidence_summary', 'phase': 'completed',
                      'message': f'Retrieved {len(ev)} source passages.'})
            on_event({'type': 'evidence', 'evidence': [e.model_dump(mode='json') for e in ev], 'retrieval_mode': actual_mode})
        if response_depth:
            # Reserve the next audit against the actual admitted evidence. The
            # response cap may be larger than the bytes safe to feed that audit.
            available_draft_tokens = limits.model_context_tokens - estimate_input_tokens(messages(AUDIT_PROMPT, payload(draft, view))) - cfg.audit_max_output_tokens - reasoning_budget(AUDIT_PROMPT) - 512
            available_draft_bytes = available_draft_tokens * 3
            if available_draft_bytes < 512:
                return finish('context_ineligible')
            cfg = cfg.model_copy(update={'draft_max_bytes': min(cfg.draft_max_bytes, available_draft_bytes)})
        draft_data = payload(None,view)
        draft_reserve = min(cfg.draft_max_output_tokens*4,cfg.draft_max_bytes)
        audit_reserve = (AUDIT_PROMPT,payload(draft,view),cfg.audit_max_output_tokens,draft_reserve)
        requests = [(DRAFT_PROMPT,draft_data,cfg.draft_max_output_tokens,0)] if view.spans else []
        if method_id in {'B2','P1'}:
            requests.append(audit_reserve)
        if not fits(requests, cfg.final_audit_reserve_seconds if view.spans and method_id in {'B2','P1'} else 0):
            return finish('context_ineligible' if method_id=='B0' else 'budget_limited')
        if view.spans:
            try:
                draft = DraftAnswer.model_validate(await stage('draft0',DRAFT_PROMPT,draft_data,cfg.draft_max_output_tokens,
                    cfg.final_audit_reserve_seconds if method_id in {'B2','P1'} else 0))
                if len(draft.claims)>cfg.max_claims:
                    raise ValueError('Too many claims for resolved configuration')
            except Exception as error:
                from backend.app.agent.model_router import normalize_provider_error
                err_cat = normalize_provider_error(error)
                if (
                    deep_research
                    and 'complete_source_admitted' in trace.decisions
                    and compact_view is not None
                    and compact_view is not view
                    and err_cat in {'provider_timeout', 'truncated_output'}
                    and (deadline - time.monotonic()) > (cfg.final_audit_reserve_seconds + 20.0)
                ):
                    view = compact_view
                    trace.decisions.append('compact_view_fallback_after_draft_timeout')
                    cfg = cfg.model_copy(update={'enable_reasoning': False})
                    draft_data = payload(None, view)
                    try:
                        draft = DraftAnswer.model_validate(await stage('draft0', DRAFT_PROMPT, draft_data, cfg.draft_max_output_tokens,
                            cfg.final_audit_reserve_seconds if method_id in {'B2', 'P1'} else 0))
                        if len(draft.claims) > cfg.max_claims:
                            raise ValueError('Too many claims for resolved configuration')
                    except Exception as retry_error:
                        return finish('generation_error', error=retry_error)
                else:
                    return finish('generation_error',error=error)
        if method_id in {'B0','B1'}:
            blocks = [AnswerBlock(text=c.text,evidence_ids=c.evidence_ids) for c in draft.claims
                      if c.kind=='finding' and c.evidence_ids and set(c.evidence_ids)<=set(view.parent_ids)]
            outcome = 'answered' if blocks and len(blocks)==len(draft.claims) and draft.disposition=='answered' else 'partial' if blocks else 'abstained'
            state = {'answered':RunState.COMPLETED,'partial':RunState.PARTIAL,'abstained':RunState.EVIDENCE_ONLY}[outcome]
            return finish('sufficient' if blocks else 'no_evidence_returned',
                (state,blocks,outcome,[],None if blocks else 'Not enough evidence was found in the passages checked.'),'not_run')
        try:
            report = validate_report(await stage('audit0',AUDIT_PROMPT,payload(draft,view),cfg.audit_max_output_tokens),draft,view)
            if len(report.aspects)>cfg.max_question_aspects:
                raise ValueError('Too many aspects for resolved configuration')
        except Exception as error:
            return finish('verification_error',verification='failed',error=error)
        trace.stages[-1]['output']=report.model_dump(mode='json')
        active_report = report
        memory_draft = draft
        summary.verification_state = 'verified'
        snapshot = release_supported(draft,report,view,allow_proposals=response_intent=='ideas',language=response_language)
        initial_view = view
        if method_id=='B2':
            return finish('verification_only',snapshot)
        sufficient = all(a.evidence_sufficiency=='sufficient' for a in report.aspects)
        correct = snapshot[2]=='answered'
        if correct and not cfg.always_recover:
            return finish('sufficient',snapshot)
        queries = valid_recovery_queries(report,draft,view,question)[:cfg.max_recovery_queries]
        action = 'correct_from_current' if sufficient else 'retrieve_then_correct'
        if action=='retrieve_then_correct' and not queries:
            return finish('no_valid_recovery_query',snapshot)
        frozen = [QuestionAspect(aspect_id=a.aspect_id,text=a.text) for a in report.aspects]
        # Reserve an expanded view and the not-yet-produced bounded corrected draft.
        # Tiny papers cannot produce a full context window during recovery. Use
        # their known exact source upper bound rather than a fictitious full one.
        possible_source_bytes = len(canonical([make_span(c,paper_id,owner_id,source_version).model_dump(mode='json') for c in chunks]+[s.model_dump(mode='json') for s in supplemental_spans]).encode())
        extra_context = max(0,min(cfg.max_context_bytes,possible_source_bytes)-view.token_estimate) if not sufficient else 0
        correction_data = payload(draft,view,frozen,report)
        final_data = payload(DraftAnswer(claims=[],disposition='abstained'),view,frozen)
        required = [(CORRECTION_PROMPT,correction_data,cfg.correction_max_output_tokens,extra_context),
                    (AUDIT_PROMPT,final_data,cfg.audit_max_output_tokens,extra_context+min(cfg.correction_max_output_tokens*4,cfg.draft_max_bytes))]
        seconds = cfg.minimum_correction_seconds+cfg.final_audit_reserve_seconds+(cfg.recovery_retrieval_reserve_seconds if not sufficient else 0)
        if not fits(required,seconds):
            return finish('budget_limited',snapshot)
        trace.decisions.append(action)
        summary.recovery_rounds = 1
        if action=='retrieve_then_correct':
            summary.retrieval_rounds += 1
            try:
                # Audit-fixed queries are independent. Keep evidence packing in
                # query order so concurrency cannot change the exposed context.
                unique_queries = list(dict.fromkeys(query.query if cfg.adaptive_queries else question for query in queries))
                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(retrieval(query, cfg.recovery_top_k_per_query,
                        cfg.minimum_correction_seconds + cfg.final_audit_reserve_seconds)) for query in unique_queries]
                # Report the last query in declared order, independent of finish order.
                final_observation = trace.retrievals[-1]
                actual_mode, fallback = final_observation['retrieval_mode'], final_observation['fallback_reason']
                for task in tasks:
                    paper_view = pack_evidence(task.result(),chunks=chunks,paper_id=paper_id,owner_id=owner_id,
                        source_version=source_version,config=paper_cfg,previous=paper_view,with_equation_context=True,
                        prioritize_equations=bool(workflow and 'derive' in workflow.skills))
                merge_cfg = _resolve_merge_config(cfg, supplemental_spans, deep_research=deep_research)
                view = merge_source_views(paper_view,supplemental_spans,config=merge_cfg)
                trace.evidence_views.append(view.model_dump(mode='json'))
                if view.context_hash==initial_view.context_hash:
                    return finish('no_new_evidence',snapshot)
                if deep_research and on_event:
                    on_event({'type': 'evidence', 'evidence': [e.model_dump(mode='json') for e in view_evidence(view)],
                              'retrieval_mode': actual_mode})
            except Exception as error:
                view = initial_view
                denied = _find_admission_denial(error)
                if denied is not None:
                    raise denied
                return finish('retrieval_error',snapshot,'initial_only',True,error=error)
        # Check the actual expanded audit payload before spending a correction.
        required = [(CORRECTION_PROMPT,payload(draft,view,frozen,report),cfg.correction_max_output_tokens,0),
                    (AUDIT_PROMPT,payload(DraftAnswer(claims=[],disposition='abstained'),view,frozen),
                     cfg.audit_max_output_tokens,min(cfg.correction_max_output_tokens*4,cfg.draft_max_bytes))]
        if not fits(required,cfg.minimum_correction_seconds+cfg.final_audit_reserve_seconds):
            view = initial_view
            return finish('budget_limited',snapshot,'initial_only')
        summary.correction_count = 1
        try:
            corrected = DraftAnswer.model_validate(await stage('correction1',CORRECTION_PROMPT,
                payload(draft,view,frozen,report),cfg.correction_max_output_tokens,cfg.final_audit_reserve_seconds))
            if len(corrected.claims)>cfg.max_claims:
                raise ValueError('Too many corrected claims')
        except Exception as error:
            view = initial_view
            return finish('generation_error',snapshot,'initial_only',True,error=error)
        try:
            final_report = validate_report(await stage('audit1',AUDIT_PROMPT,payload(corrected,view,frozen),
                cfg.audit_max_output_tokens),corrected,view,frozen)
        except Exception as error:
            view = initial_view
            return finish('verification_error',snapshot,'initial_only',True,error=error)
        trace.stages[-1]['output']=final_report.model_dump(mode='json')
        active_report = final_report
        memory_draft = corrected
        final = release_supported(corrected,final_report,view,allow_proposals=response_intent=='ideas',language=response_language)
        result = finish('corrected' if final[2]=='answered' else 'recovery_limit',final)
        # Admit only exact quotations from released citations; no draft prose memory.
        allowed = set(result.emitted_citation_ids)
        result.memory_candidates = [m for m in corrected.memory_candidates if m.evidence_id in allowed and
            any(m.quote in s.text and s.parent_passage_id==m.evidence_id for s in view.spans)]
        return result
    except asyncio.CancelledError:
        # Caller owns terminal cancellation and usage settlement. Never return draft.
        raise
