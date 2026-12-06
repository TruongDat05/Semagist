"""Bounded research modes, authentic source snapshots and response-depth profiles."""
import asyncio
import hashlib
import time
import re
from backend.app.agent.schemas import EvidenceSpan
from backend.app.agent.progress import operation
from backend.app.retrieval.context import digest, make_span

RESEARCH_FIELDS = {'research_mode', 'response_depth', 'external_search', 'comparison_paper_ids', 'deep_research'}
MODE_GUIDANCE = {
    'ask_paper': 'Answer the specific question using the relevant paper sections.',
    'explain': 'Teach the intuition, exact formulation, variable definitions, assumptions, worked implications and limitations. Derivations must follow the supplied premises.',
    'literature_review': 'Organize available literature by research question and methodology, compare evidence, identify coverage gaps and state the limits of abstract-only sources.',
    'compare': 'Compare the supplied papers on problem, assumptions, method, complexity, evaluation and limitations. Distinguish incomparable tasks or metrics. Never infer absent experimental details.',
    'deep_research': 'Develop a connected synthesis of source evidence, mathematical mechanisms, alternatives, limitations and meaningful research directions; explicitly state uncertainties.',
    'ideas': 'Develop the requested number of falsifiable hypotheses from 1-2 directly relevant paper premises. Focus on the proposed mechanism, controlled baseline, ablation, metric and consistent failure criterion. Omit unrelated historical benchmark scores and model configurations unless reproduction is requested. Choose a clearly hypothetical experimental baseline when the source does not establish its full configuration; never combine reported results with hypothetical settings.',
    'experiments': 'Design a feasible controlled experiment from 1-2 relevant mechanism/constraint premises. Specify a testable hypothesis, controlled baseline, isolated ablation, metrics, resource assumptions and consistent failure criteria. New configurations and thresholds are explicitly chosen design assumptions. Omit unrelated benchmark results; a historical model baseline requires its exact variant configuration and matching results. Do not repeat the same plan or criteria across claims.',
}
DEPTH_GUIDANCE = {
    'concise': 'Give a direct answer in 1-3 focused claims; include the essential equation or caveat when needed.',
    'standard': 'Develop the requested mechanisms, equations and evidence in coherent paragraphs. Scale detail to the question; cover all requested aspects without repetition or filler.',
    'deep': 'Give a thorough technical treatment where sources permit: intuition, formalism and symbols, derivation/method, implementation strategy, evidence, limitations and follow-up directions. Simple questions remain short. State missing evidence explicitly.',
}


def research_settings(settings, depth, *, deep_research: bool = False):
    """Allow detailed output while retaining the configured context and global limits.

    No model/reasoning switch unless the user explicitly enables `deep_research`;
    the existing single-model profile and one-repair contract apply at every depth.
    A larger output cap is permission, never a word target.
    """
    cap, byte_cap, audit_cap = {
        'concise': (1800, 6000, 2400),
        'standard': (3600, 11000, 3800),
        'deep': (6000, 18000, 5600),
    }[depth]
    resolved = settings.model_copy(deep=True)
    cfg, limits = resolved.answering, resolved.limits
    cfg.draft_max_output_tokens = cap
    cfg.correction_max_output_tokens = cap
    cfg.draft_max_bytes = byte_cap
    if depth == 'deep':
        cfg.max_unique_parent_evidence = 15
        cfg.max_context_bytes = max(cfg.max_context_bytes, 22000)
        cfg.max_claims = 14
    elif depth == 'standard':
        cfg.max_unique_parent_evidence = max(cfg.max_unique_parent_evidence, 10)
        cfg.max_context_bytes = max(cfg.max_context_bytes, 16000)
    # Audit prose has a separate cap; source bindings must not be truncated.
    cfg.audit_max_output_tokens = audit_cap
    limits.max_final_answer_tokens = cap
    reasoning_reserve = 0
    if deep_research:
        cfg.enable_reasoning = True
        # Use bounded thinking for both synthesis and source audits. Live stage
        # replays show that effort alone does not bound latency, so also cap
        # total output; a short audit thinking pass catches numerical mismatches
        # missed by a direct audit.
        cfg.reasoning_effort = 'low'
        cfg.reasoning_budget_tokens = {'concise': 2048, 'standard': 3072, 'deep': 4096}[depth]
        cfg.audit_max_output_tokens = max(cfg.audit_max_output_tokens, 6144 if depth == 'concise' else 8192)
        reasoning_reserve = cfg.reasoning_budget_tokens * 2 + min(cfg.reasoning_budget_tokens, 2048) * 2
        cfg.final_audit_reserve_seconds = 25.0
        cfg.minimum_correction_seconds = 45.0
        cfg.recovery_retrieval_reserve_seconds = 10.0
        # The verified provider catalog admits 1M tokens. Keep a conservative
        # local window, with room for evidence, serialized drafts and thinking.
        limits.model_context_tokens = max(limits.model_context_tokens or 0, 131072)
        limits.max_provider_attempts = max(limits.max_provider_attempts, 8)
        cfg.max_unique_parent_evidence = max(cfg.max_unique_parent_evidence, 512)
        cfg.max_spans = max(cfg.max_spans, 1024)
        cfg.max_context_bytes = max(cfg.max_context_bytes, 350000)
    limits.max_output_tokens = max(limits.max_output_tokens, cap * 2 + cfg.audit_max_output_tokens * 2 + reasoning_reserve + 1024)
    limits.max_input_tokens = max(limits.max_input_tokens, 360000 if deep_research else 96000 if depth == 'deep' else 80000)
    if deep_research:
        # One request-wide deadline includes scope, retrieval, synthesis, both
        # audits and the optional repair. Leave five seconds for final delivery
        # against the interactive <200s goal, even with a slower base profile.
        limits.turn_timeout_seconds = 195.0
        # A single synthesis can exceed 90s when the provider slows down.
        # Allow it to finish inside the shared deadline instead of restarting
        # the same expensive request and exhausting the remaining turn.
        limits.model_timeout_seconds = 130.0
    else:
        limits.turn_timeout_seconds = max(limits.turn_timeout_seconds, {'concise': 120, 'standard': 180, 'deep': 300}[depth])
        limits.model_timeout_seconds = max(limits.model_timeout_seconds, 150.0 if depth == 'deep' else 90)
    return resolved


def request_fingerprint_payload(req):
    """Keep retry fingerprints for old default requests byte-compatible."""
    data = req.model_dump(exclude={'request_id'})
    for key in RESEARCH_FIELDS:
        default = [] if key == 'comparison_paper_ids' else type(req).model_fields[key].default
        if data[key] == default:
            data.pop(key)
    return data


def should_search(req, plan):
    if req.external_search == 'off':
        return False
    return req.external_search == 'on' or plan.scope == 'literature' or req.research_mode in {'literature_review', 'deep_research'} or (req.research_mode == 'compare' and not req.comparison_paper_ids)


def external_span(paper, owner_id):
    item = paper.to_evidence_item()
    text = item.text
    ext_hash = digest([owner_id, paper.paper_id, text])[:8]
    return EvidenceSpan(span_id=f'sp_{ext_hash}',
        paper_id=paper.paper_id, owner_id=owner_id, source_version='api-snapshot:'+hashlib.sha256(text.encode()).hexdigest(),
        parent_passage_id=item.parent_passage_id, offset_start=0, offset_end=len(text), text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(), locator=item.locator,
        section_path='External abstract / '+paper.title, source_type='external', source_title=paper.title, source_url=paper.url)


def comparison_context_chunks(chunks, ranked, query, sections=(), top_k=3, question=None, include_abstract=True):
    """Ground a comparison's central mechanism before incidental implementation hits."""
    from backend.app.retrieval.bm25 import BM25Index
    abstract = None
    if include_abstract:
        abstract = next((chunk for chunk in chunks if re.search(r'\babstract\b', chunk.section_path, re.I)), None)
        if abstract is None:
            abstract = next(
                (chunk for chunk in chunks
                 if (chunk.section_id == 'page_1' or chunk.paragraph_order <= 4)
                 and not re.search(r'@|grants permission|equal contribution|conference paper at|university|facebook ai|google research|deepmind|arxiv:', chunk.text[:300], re.I)
                 and re.search(r'\babstract\b|\bwe\s+(?:present|propose|introduce)\b|\bdominant\s+sequence\b', chunk.text[:260], re.I)),
                None,
            )
        if abstract is None:
            p1 = [
                c for c in chunks
                if (c.section_id == 'page_1' or c.paragraph_order <= 4)
                and not re.search(r'@|grants permission|equal contribution|university|facebook ai|google research|deepmind|arxiv:', c.text[:300], re.I)
                and len(c.text) >= 160
            ]
            if p1:
                abstract = min(p1, key=lambda c: c.paragraph_order)
    excluded = r'abstract|introduct|related\s+work|background|appendi|references|bibliograph|conclusion|limitation|future|experiments?|evaluat|results?|tasks?|datasets?'
    core = []
    for chunk in chunks:
        paths = [chunk.section_path,*[section['path'] for section in sections if
            chunk.section_id == section['section_id'] or chunk.section_id.startswith(section['section_id']+'.')]]
        optional_extension = re.match(r'^\s*(?:\d+(?:\.\d+)*\s*)?(?:extensions?|variants?)\b',chunk.section_path,re.I)
        if not optional_extension and not any(re.search(excluded,path,re.I) for path in paths):
            core.append(chunk)
    focused = [chunk for chunk,_ in BM25Index(core).search(query,top_k=top_k)] if core else []
    central = focused[:1]
    if abstract:
        # A core section explicitly named by the abstract often describes a
        # complementary mechanism that generic whole-paper ranking overlooks.
        summary = re.sub(r'\s+',' ',abstract.text.casefold())
        named = {}
        for chunk in core:
            heading = re.sub(r'^\s*\d+(?:\.\d+)*\s*','',chunk.section_path).strip().casefold()
            if len(heading.split())>=2 and len(heading)>=6 and heading in summary:
                named.setdefault((chunk.section_id,heading),[]).append(chunk)
        for (_,heading),group in named.items():
            matches = BM25Index(group).search(query+' '+heading,top_k=1)
            central.append(matches[0][0] if matches else group[0])
    central = list({chunk.parent_passage_id:chunk for chunk in central}.values())[:2]
    # When two complementary mechanism spans are needed, they are the primer;
    # leave room for the strongest query-specific measured/evaluation source.
    needs_measured = re.search(r'benchmarks?|measured|hardware|runtime|speedups?|experimental\s+results?',question or query,re.I)
    abstract_cont = None
    if abstract is not None and not re.search(r'[.!?]["\')\]]?\s*$', abstract.text.rstrip()):
        abstract_cont = next(
            (
                c for c in chunks
                if c.section_id == abstract.section_id
                and c.paragraph_order == abstract.paragraph_order + 1
                and c.parent_passage_id != abstract.parent_passage_id
            ),
            None,
        )
    if needs_measured and len(central)>=2 and ranked:
        candidates = central+ranked[:1]+([abstract] if abstract else [])+([abstract_cont] if abstract_cont else [])
    else:
        candidates = ([abstract] if abstract else [])+([abstract_cont] if abstract_cont else [])+central
    if re.search(r'replace|roles?|optimi[sz]|updates?|algorithms?|thay thế|vai trò', question or query, re.I):
        algorithms = [c for c in chunks if re.match(r'^\s*Algorithm\s+[1-9]\d*\s*[:.]', c.text, re.I)]
        if algorithms:
            # The mechanism itself must enter alongside the abstract when
            # comparing method roles; lexical mentions in introductions can
            # otherwise crowd out the algorithm's actual update steps.
            candidates = ([abstract] if abstract else []) + algorithms[:1] + candidates
    candidates.extend(ranked)
    candidates.extend(focused[1:])
    if not include_abstract:
        candidates = [c for c in candidates if not re.search(r'\babstract\b', c.section_path, re.I)]
    selected,seen = [],set()
    for chunk in candidates:
        if chunk.parent_passage_id not in seen:
            selected.append(chunk);seen.add(chunk.parent_passage_id)
        if len(selected)>=top_k:
            break
    return selected


async def read_external_comparison(paper, query, owner_id, on_event, deadline):
    """Read the official, identity-checked arXiv HTML when available."""
    from backend.app.catalog import CatalogPaper, fetch_document
    from backend.app.catalog_reader import parse_reader
    from backend.app.core.config import get_settings
    from backend.app.retrieval.bm25 import BM25Index
    from backend.app.retrieval.chunking import chunk_paper
    if get_settings().mock_providers:
        return []
    selected = []
    try:
        with operation(on_event, 'comparing_papers', 'Reading full text of ' + paper.title + '…',
                       operation_id='external-' + paper.paper_id,
                       completed=lambda: f'Extracted {len(selected)} full-text passages from {paper.title}.'):
            async with asyncio.timeout(max(.001, min(15, deadline - time.monotonic() - 5))):
                arxiv_id = paper.paper_id.removeprefix('arxiv:')
                html_url = 'https://arxiv.org/html/' + arxiv_id
                doc = await fetch_document(html_url, ttl=86400)
                metadata = CatalogPaper(id=arxiv_id, title=paper.title, authors=paper.authors, abstract=paper.abstract,
                    published=str(paper.year or ''), categories=[], primary_category='', html_url=html_url, abstract_url=paper.url)
                document = parse_reader(metadata, doc.body, doc.fetched_at, doc.state)
            chunks = chunk_paper(document.ingest.paragraphs, paper_id=paper.paper_id)
            ranked = [chunk for chunk, _ in BM25Index(chunks, include_source_labels=True).search(query, top_k=8)]
            selected = comparison_context_chunks(chunks, ranked, query, top_k=3, question=query, include_abstract=False)
        spans = []
        for chunk in selected:
            span = make_span(chunk, paper.paper_id, owner_id, document.paper.id)
            fragment = span.locator.element_id
            source_url = document.paper.html_url + ('#' + fragment.removeprefix('pl-') if fragment else '')
            cmp_parent = 'cmp_' + digest(paper.paper_id)[:12] + '_' + span.parent_passage_id
            cmp_hash = digest([owner_id, paper.paper_id, cmp_parent, span.text_hash])[:8]
            spans.append(span.model_copy(update={
                'span_id': f'sp_{cmp_hash}',
                'parent_passage_id': cmp_parent,
                'source_type': 'comparison', 'source_title': paper.title, 'source_url': source_url,
                'section_path': 'External full text: ' + paper.title + ' / ' + span.section_path}))
        return spans
    except Exception:
        return []  # The verified abstract remains available for this source.


def requests_numerical_example(question):
    if re.search(r"\b(?:without|avoid|do not|don't|no)\b.{0,25}\b(?:numerical|numeric|toy|worked)\b.{0,15}\bexample\b|không.{0,20}ví dụ|pas.{0,15}exemple",question,re.I):
        return False
    return bool(re.search(r'\b(?:numerical|numeric|toy|worked)\b.*\bexample\b|\bexample\b.*\b(?:numerical|numeric|toy)\b|ví dụ.*(?:số|cụ thể)|exemple numérique',question,re.I))


def requests_attention_dimensions(question):
    return (bool(re.search(r'dimensions?|shapes?|kích thước',question,re.I)) and
        all(re.search(r'\b'+name+r'\b',question) for name in ('Q','K','V')))


def attention_dimension_span(question, view, owner_id, paper_id):
    """Exact dimensional inference from an admitted attention formula/definitions."""
    if not requests_attention_dimensions(question):
        return None
    formula = next((s for s in view.spans if s.source_type=='paper' and re.search(r'(?:Attention|attention).*softmax',s.text,re.S) and 'Q' in s.text and 'V' in s.text),None)
    definitions = next((s for s in view.spans if s.source_type=='paper' and all(t in s.text.lower() for t in ('queries','keys','dimension')) and ('d_v' in s.text or 'd_{v}' in s.text)),None)
    if formula is None or definitions is None:
        return None
    text = (r'DERIVED DIMENSIONAL ANALYSIS, not an experiment. Premises are the paper attention formula in '+formula.parent_passage_id+
        ' and the query/key/value definitions in '+definitions.parent_passage_id+'. '+
        r'Choose rows as vectors. Introduce n_q as the number of queries and n_k as the number of key/value pairs; these are explanatory symbols introduced here. '
        r'The source specifies query/key feature width d_k and value feature width d_v. Matrix multiplication compatibility then gives '
        r'$Q\in\mathbb{R}^{n_q\times d_k}$, $K\in\mathbb{R}^{n_k\times d_k}$, $V\in\mathbb{R}^{n_k\times d_v}$. '
        r'Thus $QK^T\in\mathbb{R}^{n_q\times n_k}$; row-wise softmax preserves that shape, and multiplication by V produces '
        r'$\mathrm{Attention}(Q,K,V)\in\mathbb{R}^{n_q\times d_v}$. Each query receives a weighted combination of n_k value rows. '
        r'Self-attention has n_q=n_k=n for one sequence; cross-attention may have unequal query and key sequence lengths. '
        r'This is a symbolic inference under the declared row convention, not a claim that the paper uses the introduced n_q/n_k notation.')
    key='calc_dims_'+digest([paper_id,formula.span_id,definitions.span_id,text])[:28]
    return EvidenceSpan(span_id='sp_'+digest([owner_id,key])[:8],paper_id=paper_id,owner_id=owner_id,
        source_version='attention-dimensions-v1',parent_passage_id=key,offset_start=0,offset_end=len(text),text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),locator=formula.locator,
        section_path='Derived matrix dimensions',source_type='calculation',source_title='Attention matrix dimensions (derived)')


def compute_attention(query, keys, values):
    """Small, explicit matrix calculation; no model-written code or eval."""
    import numpy as np
    q,k,v = [np.asarray(x,dtype=float) for x in (query,keys,values)]
    if any(x.ndim != 2 or max(x.shape)>16 or min(x.shape)<1 or not np.isfinite(x).all() for x in (q,k,v)):
        raise ValueError('Use finite nonempty matrices with at most 16 rows and columns')
    if q.shape[1] != k.shape[1] or k.shape[0] != v.shape[0]:
        raise ValueError('Attention matrix dimensions are incompatible')
    if any(np.abs(x).max()>1e6 for x in (q,k,v)):
        raise ValueError('Illustrative matrix values exceed the numerical bound')
    scores = q @ k.T / np.sqrt(q.shape[1])
    weights = np.exp(scores - scores.max(axis=-1,keepdims=True))
    weights /= weights.sum(axis=-1,keepdims=True)
    output = weights @ v
    return {name:np.round(x,8).tolist() for name,x in [('Q',q),('K',k),('V',v),('scaled_scores',scores),('weights',weights),('output',output)]}


def illustrative_attention_span(question, view, owner_id, paper_id):
    """Compute declared teaching inputs only when requested and source-anchored."""
    if not requests_numerical_example(question):
        return None
    premise = next((s for s in view.spans if s.source_type=='paper' and re.search(r'(?:Attention|attention).*softmax',s.text,re.S) and 'Q' in s.text and 'V' in s.text),None)
    if premise is None:
        return None
    # User-specified numerical inputs need a separate typed input workflow. Do
    # not replace them silently with the default teaching example.
    if re.search(r'\b[QKV]\s*=|\[\s*-?\d|d_?k\s*=\s*\d',question,re.I):
        return None
    result = compute_attention([[1,0]],[[1,0],[0,1]],[[1,2],[3,4]])
    import json
    text = ('ILLUSTRATIVE DERIVED CALCULATION, not an experiment or value reported by the paper. '
        'The following Q, K and V are explicitly chosen teaching inputs. One query, two key/value rows, d_k=2, d_v=2. '
        'Premise: scaled dot-product attention in source passage '+premise.parent_passage_id+'. '
        'Compute scores=Q K^T/sqrt(d_k), a stable row-wise softmax, then output=weights V. '
        'Verified numerical computation (rounded to 8 decimal places): '+json.dumps(result)+'. '
        'Output shape is 1 by 2. These chosen inputs illustrate the formula; they are not authors findings.')
    key='calc_'+digest([paper_id,premise.span_id,text])[:32]
    return EvidenceSpan(span_id='sp_'+digest([owner_id,key])[:8],paper_id=paper_id,owner_id=owner_id,
        source_version='attention-numpy-v1',parent_passage_id=key,offset_start=0,offset_end=len(text),text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),locator=premise.locator,
        section_path='Illustrative derived calculation',source_type='calculation',source_title='Verified illustrative attention calculation')


async def supplemental_sources(req, plan, owner_id, run_id, deadline, on_event, *, workflow=None):
    """Only server-fetched bibliographic records and owner-authorized papers enter."""
    from backend.app.cache.paper_store import get_paper_status, get_paper_chunks
    from backend.app.retrieval.scholarly import search_external_scholarly, resolve_primary_paper, search_openalex
    from backend.app.retrieval.hybrid import retrieve_hybrid
    from backend.app.core.config import get_settings
    from backend.app.core.db import get_connection
    search = req.external_search != 'off' and (should_search(req, plan) or bool(workflow and workflow.needs_external))
    supplied = [get_paper_status(paper_id, owner_id) for paper_id in [req.paper_id, *req.comparison_paper_ids]]
    def identity(paper_id):
        return re.sub(r'v\d+$', '', paper_id.removeprefix('arxiv:'))

    async def literature():
        related = []
        resolved_targets = []
        targets = plan.external_targets if workflow else []
        query = plan.query or plan.paper_query or req.question
        queries = list(dict.fromkeys(q.strip() for q in [query, *plan.external_queries] if q.strip()))[:3]
        topic_context = f'{query} {plan.resolved_question or req.question}'
        try:
            target_desc = f'Resolving {", ".join(targets)}…' if targets else 'Searching scholarly literature…'
            with operation(on_event, 'searching_literature', target_desc,
                           completed=lambda: (
                               f'Located {len(related)} sources: ' + ', '.join(p.title[:48] for p in related[:3])
                               if related else 'External academic search returned no matches.'
                           )):
                discovery = not targets or ('compare' not in workflow.skills or 'literature_review' in workflow.skills)
                target_tasks = [
                    (target, asyncio.create_task(resolve_primary_paper(target, context_query=topic_context)))
                    for target in targets
                ]
                discovery_tasks = []
                if discovery:
                    for search_query in queries:
                        discovery_tasks.append(asyncio.create_task(search_external_scholarly(search_query, max_results=6 if workflow else 4)))
                        if not get_settings().mock_providers:
                            discovery_tasks.append(asyncio.create_task(search_openalex(search_query, max_results=6 if workflow else 4)))
                all_tasks = [task for _, task in target_tasks] + discovery_tasks
                try:
                    done, _ = await asyncio.wait(all_tasks, timeout=max(.001, min(40 if req.deep_research else 20, deadline - time.monotonic() - 5)))
                finally:
                    for task in all_tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*all_tasks, return_exceptions=True)

                seen = {identity(status.arxiv_id) for status in supplied if status}
                # Admit resolved primary targets first so generic discovery never crowds them out.
                for target, task in target_tasks:
                    if task not in done or task.cancelled():
                        continue
                    try:
                        paper = task.result()
                    except BaseException:
                        paper = None
                    if not paper:
                        continue
                    key = identity(paper.paper_id)
                    if key not in seen:
                        seen.add(key)
                        related.append(paper)
                        resolved_targets.append(paper)

                discovery_failed = True
                candidates, scores = {}, {}
                for task in discovery_tasks:
                    if task not in done or task.cancelled():
                        continue
                    try:
                        batch = task.result()
                        discovery_failed = False
                    except BaseException:
                        batch = []
                    for rank, paper in enumerate(batch or [], 1):
                        key = identity(paper.paper_id)
                        if key not in seen:
                            candidates.setdefault(key, paper)
                            scores[key] = scores.get(key, 0) + 1/(60+rank)
                for key in sorted(candidates, key=lambda k:scores[k], reverse=True):
                    seen.add(key)
                    related.append(candidates[key])
                if not related and not target_tasks and discovery_tasks and discovery_failed:
                    raise RuntimeError('Scholarly providers unavailable')
        except Exception:
            pass
        if req.deep_research and related:
            from backend.app.providers.client import RetrievalClient
            client = RetrievalClient(owner_id=owner_id, request_id=run_id, run_id=run_id)
            # Rerank the multi-query union against the resolved research need,
            # not provider recency or arrival order. Keep explicit targets first.
            pool = related[:36]
            try:
                with operation(on_event, 'ranking_literature', 'Checking which papers address the research question…'):
                    async with asyncio.timeout(max(.001, min(20, deadline-time.monotonic()-5))):
                        ranked = await client.rerank(plan.resolved_question or req.question,
                            [p.title+'\n'+p.abstract[:6000] for p in pool])
                related = list(resolved_targets)
                ids = {identity(p.paper_id) for p in related}
                titles = {p.title.casefold() for p in related}
                for index, _ in ranked:
                    paper = pool[index]
                    if identity(paper.paper_id) not in ids and paper.title.casefold() not in titles:
                        related.append(paper)
                        ids.add(identity(paper.paper_id)); titles.add(paper.title.casefold())
            except Exception as error:
                if getattr(error, 'admission_denied', False):
                    raise
        papers = related[:6 if req.deep_research else 4 if workflow else 3]
        if not papers:
            return [], ['External academic search returned no usable sources or was unavailable.']
        spans = [external_span(paper, owner_id) for paper in papers]
        full_text_titles = []
        if workflow and ({'compare', 'literature_review', 'ideas', 'experiments'} & set(workflow.skills)):
            html_candidates = [p for p in (resolved_targets or papers) if p.paper_id.startswith('arxiv:')][:3]
            requests = [read_external_comparison(paper, plan.paper_query or req.question, owner_id, on_event, deadline)
                        for paper in html_candidates]
            for paper, group in zip(html_candidates, await asyncio.gather(*requests)):
                if group:
                    full_text_titles.append(paper.title)
                    spans.extend(group)
        notice = (
            f'Full-text passages read for: {"; ".join(full_text_titles)}. Remaining bibliographic hits are abstract-only.'
            if full_text_titles else
            'Bibliographic hits are abstract-only unless a full-text comparison passage is cited.'
        )
        return spans, [notice]

    async def comparison(paper_id, index, top_k_override=None):
        status = get_paper_status(paper_id, owner_id)
        if not status or not status.lexical_ready:
            raise ValueError('Comparison paper is unavailable or unauthorized')
        chunks = get_paper_chunks(paper_id, owner_id)
        cfg = get_settings().retrieval
        top_k = top_k_override if top_k_override is not None else (6 if req.deep_research else 4 if workflow else 3)
        with operation(on_event, 'comparing_papers', 'Retrieving evidence from '+status.title+'…',
                       operation_id=f'comparison-{index}',
                       completed=lambda: f'Found {len(result.evidence)} ranked passages in {status.title}.'):
            result = await retrieve_hybrid(query=plan.paper_query or req.question, chunks=chunks, mode=cfg.default_mode,
                top_k=top_k, paper_id=paper_id, owner_id=owner_id, request_id=run_id, retrieval_config=cfg,
                facets=tuple(plan.paper_facets) if workflow else ())
        row = get_connection().execute('SELECT canonical_url FROM papers WHERE paper_id=? AND owner_id=?', (paper_id, owner_id)).fetchone()
        ranked = []
        for item in result.evidence:
            chunk = next((c for c in chunks if c.parent_passage_id == item.parent_passage_id and c.text == item.text and c.passage_id in item.contributing_chunks), None)
            if chunk is None:
                raise ValueError('Comparison retrieval did not match its indexed source')
            ranked.append(chunk)
        sections = get_connection().execute('SELECT section_id,path FROM sections WHERE paper_id=?',(paper_id,)).fetchall()
        selected = comparison_context_chunks(chunks,ranked,plan.paper_query or req.question,sections,
                                             top_k=top_k,question=req.question)
        if req.deep_research:
            seen={c.passage_id for c in selected}
            selected=[*selected,*[c for c in chunks if c.passage_id not in seen]]
        spans = []
        for chunk in selected:
            span = make_span(chunk, paper_id, owner_id, status.version)
            cmp_parent = 'cmp_' + digest(paper_id)[:12] + '_' + span.parent_passage_id
            cmp_hash = digest([owner_id, paper_id, status.version, cmp_parent, span.offset_start,span.offset_end,span.text_hash])[:8]
            fragment = span.locator.element_id.removeprefix('pl-') if span.locator and span.locator.element_id else ''
            base_url = row['canonical_url'] or ''
            source_url = f'{base_url}#{fragment}' if (base_url and fragment and '#' not in base_url) else base_url
            span = span.model_copy(update={'span_id': f'sp_{cmp_hash}',
                'parent_passage_id': cmp_parent,
                'source_type':'comparison', 'source_title':status.title, 'source_url':source_url,
                'section_path':'Comparison paper: '+status.title+' / '+span.section_path})
            spans.append(span)
        return spans

    async def owned_library(excluded_ids):
        from backend.app.cache.paper_store import get_bm25_index, list_owned_ready_papers
        from backend.app.retrieval.bm25 import tokenize_text

        lib_query = ' '.join(p for p in (plan.paper_query, plan.resolved_question) if p).strip() or req.question
        q_tokens = set(tokenize_text(lib_query))
        candidates = list_owned_ready_papers(owner_id, exclude_paper_ids=excluded_ids, limit=20)
        scored = []
        with operation(on_event, 'searching_library', 'Searching your saved papers…',
                       completed=lambda: f'Scanned {len(candidates)} saved papers in your library.'):
            for entry in candidates:
                status = entry['status']
                pid = status.paper_id
                bm25 = get_bm25_index(pid, owner_id)
                if not bm25:
                    continue
                hits = bm25.search(lib_query, top_k=4)
                chunk_score = sum(max(0.0, float(score)) for _, score in hits[:3])
                title_tokens = set(tokenize_text(status.title))
                title_overlap = (len(q_tokens & title_tokens) / max(1, len(q_tokens))) * 6.0 if q_tokens else 0.0
                scored.append((chunk_score + title_overlap, pid, status.title))
        scored.sort(key=lambda item: (-item[0], item[1]))
        chosen = [pid for _, pid, _ in scored[:3]]
        lib_spans = []
        for idx, pid in enumerate(chosen):
            lib_spans.extend(await comparison(pid, f'lib-{idx}', top_k_override=(6 if idx == 0 else 4) if req.deep_research else (4 if idx == 0 else 2)))
        notice = (
            f'Owned-library search scanned {len(candidates)} non-expired saved papers '
            f'and inspected {len(chosen)} top matches (version suffixes preserved; no external web search).'
            if candidates else 'No other non-expired ready papers were found in your saved library.'
        )
        return lib_spans, [notice]

    comparisons = [paper_id for paper_id in dict.fromkeys(req.comparison_paper_ids) if paper_id != req.paper_id]
    use_owned_library = getattr(plan, 'source_scope', 'current_and_supplied') == 'owned_library'
    async with asyncio.TaskGroup() as group:
        literature_task = group.create_task(literature()) if search else None
        library_task = group.create_task(owned_library([req.paper_id, *comparisons])) if use_owned_library else None
        comparison_tasks = [group.create_task(comparison(pid, index)) for index, pid in enumerate(comparisons)]
    spans, notices = literature_task.result() if literature_task else ([], [])
    if library_task:
        lib_spans, lib_notices = library_task.result()
        spans.extend(lib_spans)
        notices.extend(lib_notices)
    if not search and plan.scope == 'literature' and req.external_search == 'off':
        notices.append('External search is off. Comparisons and literature claims are limited to supplied papers.')
    for task in comparison_tasks:
        spans.extend(task.result())
    return spans, notices
