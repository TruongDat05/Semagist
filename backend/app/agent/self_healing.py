"""Shared B0/B1/B2/P1 answering; final-only release with at most one repair.

This module returns a result. Product lifecycle, persistence and memory remain
with the authenticated worker; the evaluator calls this exact implementation.
"""
import asyncio
import inspect
import time
from backend.app.agent.schemas import (AgentResult, AnswerBlock, RunState, DraftAnswer,
    QuestionAspect, GroundingSummary, AnsweringTrace)
from backend.app.agent.model_router import ModelRouter, generate_reliably, stream_bounded, estimate_input_tokens, public_run_error
from backend.app.agent.prompts import DRAFT_PROMPT, AUDIT_PROMPT, CORRECTION_PROMPT, build_stage_messages, build_streaming_messages
from backend.app.agent.verification import (
    _localized_abstention_message,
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
    router = router or ModelRouter(settings=settings)
    if getattr(router, 'settings', None) is not None and deep_research:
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
    trace = AnsweringTrace()
    summary = GroundingSummary(
        method_id=method_id,
        verification_scope='citation_binding' if (stream_tokens and method_id == 'P1' and not deep_research) else 'claim_audit',
        deep_research=bool(deep_research),
        stop_reason='sufficient',
    )
    router.answering_trace, router.answering_summary = trace, summary
    view, snapshot, memory_draft, active_report = None, None, None, None
    paper_view = None
    supplemental_spans = supplemental_spans or []
    if any(s.owner_id != owner_id or s.source_type not in {'external','comparison','calculation','attachment'} for s in supplemental_spans):
        raise ValueError('Supplemental evidence belongs to another owner or source scope')
    actual_mode, fallback = None, None

    def progress(state, message):
        if on_event:
            on_event({'type':'activity','state':state,'message':message})

    def payload(draft, current, frozen=None, report=None):
        data = {'question':question,'view':current.model_dump(mode='json'),
                'response_intent':response_intent,'response_language':response_language,
                'research_mode':research_mode,'response_depth':response_depth,
                'follow_up_policy':follow_up_policy,
                'source_notices':source_notices or [], 'conversation_context':conversation_context or [],
                'user_memory':user_memory}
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
                'Deep reasoning & drafting verified claims…' if deep_research else 'Synthesizing research answer…',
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
            raw_buf = []
            last_claims = [0]
            def _progress_chunk(delta: str, _partial: str):
                raw_buf.append(delta)
                count = ''.join(raw_buf).count('"claim_id"')
                if count > last_claims[0]:
                    last_claims[0] = count
                    verb = 'Synthesizing' if name == 'draft0' else 'Revising'
                    on_event({
                        'type': 'activity', 'state': name, 'phase': 'started',
                        'operation_id': name, 'message': f'{verb} claim {count}…',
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
        rq = question_focus or question
        if rq and (retrieve is retrieve_hybrid or 'rerank_query' in inspect.signature(retrieve).parameters):
            options['rerank_query'] = rq
        observation = dict(input_hash=retrieval_key(query,top_k,chunks,paper_id,settings.retrieval,run_id),
            query=query,top_k=top_k,retrieval_mode=retrieval_mode,fallback_reason=None,evidence=[],candidate_passage_ids=[],provider_operations=[])
        if facets:
            observation.update(facets=list(facets), input_hash=digest([observation['input_hash'], facets]))
        trace.retrievals.append(observation)
        started = time.monotonic()
        start_msg = f'Finding paper passages for “{query[:100]}”…' if initial else f'Recovering missing evidence: “{query[:100]}”…'
        def _retrieval_done():
            sections = list(dict.fromkeys(e.section_heading for e in result.evidence if e.section_heading))[:3]
            suffix = f' ({", ".join(sections)})' if sections else ''
            return f'Found {len(result.evidence)} passages via {result.retrieval_mode}{suffix}.'
        try:
            with operation(on_event, state, start_msg,
                           operation_id=f'{state}-{len(trace.retrievals)}',
                           completed=_retrieval_done):
                result = await asyncio.wait_for(retrieve(query=query,chunks=chunks,mode=retrieval_mode,top_k=top_k,
                    paper_id=paper_id,owner_id=owner_id,request_id=run_id,retrieval_config=settings.retrieval,**options),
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
        if notices:
            limitations = ' '.join(filter(None,[limitations,*notices]))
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
        final_follow_ups = [] if no_suggestions else (list(memory_draft.follow_ups) if memory_draft and memory_draft.follow_ups else [])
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
                # Reserve 2 parent slots for adjacent table/equation/subsection continuations in pack_evidence.
                top_k = min(16 if deep_research else 6, workflow.evidence_target + (8 if deep_research else 0)) if workflow else cfg.initial_top_k
                # Product retrieval fuses unique parents and searches document
                # labels even when the planner only needs a single query.
                facets = tuple(paper_facets) or (initial_query or question,) if workflow else None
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
                if supplemental_spans:
                    paper_cfg = cfg.model_copy(update={'max_context_bytes':max(4000,cfg.max_context_bytes*2//3)})
                from backend.app.agent.research import requests_numerical_example, illustrative_attention_span, requests_attention_dimensions, attention_dimension_span
                calculation_slots = int(requests_numerical_example(question))+int(requests_attention_dimensions(question))
                if calculation_slots:
                    paper_cfg = paper_cfg.model_copy(update={'max_context_bytes':max(3000,paper_cfg.max_context_bytes-1800*calculation_slots),
                        'max_unique_parent_evidence':max(1,paper_cfg.max_unique_parent_evidence-calculation_slots)})
                paper_view = pack_evidence(items,chunks=chunks,paper_id=paper_id,owner_id=owner_id,source_version=source_version,
                    config=paper_cfg,with_equation_context=True, prioritize_equations=bool(workflow and 'derive' in workflow.skills))
                calculation = illustrative_attention_span(question,paper_view,owner_id,paper_id)
                if calculation:
                    progress('calculating_example','Calculating an illustrative attention example from declared inputs…')
                    supplemental_spans = [*supplemental_spans,calculation]
                dimensions = attention_dimension_span(question,paper_view,owner_id,paper_id)
                if dimensions:
                    progress('checking_dimensions','Deriving matrix shapes from the paper’s attention equation and definitions…')
                    supplemental_spans = [*supplemental_spans,dimensions]
                view = merge_source_views(paper_view,supplemental_spans,config=cfg)
                if deep_research and read_complete_source and chunks:
                    from backend.app.retrieval.context import complete_source_view
                    complete = await asyncio.to_thread(complete_source_view,chunks,paper_view,paper_id=paper_id,
                        owner_id=owner_id,source_version=source_version,config=cfg)
                    if complete is not None:
                        trial = merge_source_views(complete,supplemental_spans,config=cfg)
                        empty = DraftAnswer(claims=[],disposition='abstained')
                        data = payload(empty,trial)
                        reserves = [(DRAFT_PROMPT,data,cfg.draft_max_output_tokens,0),
                            (AUDIT_PROMPT,data,cfg.audit_max_output_tokens,cfg.draft_max_bytes),
                            (CORRECTION_PROMPT,data,cfg.correction_max_output_tokens,cfg.draft_max_bytes+cfg.audit_max_output_tokens*4),
                            (AUDIT_PROMPT,data,cfg.audit_max_output_tokens,cfg.draft_max_bytes)]
                        if not trial.truncated and fits(reserves,seconds=cfg.final_audit_reserve_seconds+cfg.minimum_correction_seconds):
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
                sections = list(dict.fromkeys(e.section_heading for e in ev if e.section_heading))[:3]
                detail = ' · '.join(sections)
                note = {'vi': f'Đã truy xuất {len(ev)} đoạn nguồn liên quan',
                        'fr': f'{len(ev)} passages pertinents récupérés',
                        'de': f'{len(ev)} relevante Quellpassagen abgerufen',
                        'zh': f'已检索到 {len(ev)} 段相关文献来源',
                        'es': f'Se recuperaron {len(ev)} pasajes relevantes',
                        'en': f'Retrieved {len(ev)} relevant source passages'}.get(
                            response_language, f'Retrieved {len(ev)} relevant source passages'
                        )
                on_event({'type': 'reasoning_summary', 'state': 'evidence_summary', 'phase': 'completed',
                          'message': note + (f': {detail}.' if detail else '.')})
                on_event({
                    'type': 'evidence',
                    'evidence': [e.model_dump(mode='json') for e in ev],
                    'retrieval_mode': actual_mode,
                })
            stream_data = payload(None, view)
            stream_msgs = build_streaming_messages(stream_data)
            gateway.stage_payload = stream_data
            before_attempts = len(router.attempts)
            stream_follow_ups = []

            def _emit_delta(delta_piece: str, acc_text: str):
                if on_event and delta_piece:
                    on_event({'type': 'delta', 'delta': delta_piece, 'text': acc_text})

            try:
                with operation(on_event, 'synthesizing_answer', 'Writing grounded research response…',
                               completed=lambda: 'Finished streaming research response.'):
                    stream_res = await stream_bounded(
                        router,
                        gateway,
                        stream_msgs,
                        deadline,
                        on_delta=_emit_delta,
                        output_token_cap=cfg.draft_max_output_tokens,
                        stage='stream',
                    )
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
                    allow_proposals=(response_intent == 'ideas'),
                    language=response_language,
                )
            summary.verification_state = 'verified' if (v_blocks and verified_cids) else 'initial_only' if v_blocks else 'not_run'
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

        if deep_research and view and view.spans and on_event:
            ev = view_evidence(view)
            sections = list(dict.fromkeys(e.section_heading for e in ev if e.section_heading))[:3]
            detail = ' · '.join(sections)
            on_event({'type': 'reasoning_summary', 'state': 'evidence_summary', 'phase': 'completed',
                      'message': f'Retrieved {len(ev)} source passages' + (f': {detail}.' if detail else '.')})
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
                view = merge_source_views(paper_view,supplemental_spans,config=cfg)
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
