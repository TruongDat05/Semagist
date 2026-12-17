"""Exact exposed source views shared by answering, verification and replay."""
import hashlib
import json
import re
from backend.app.agent.schemas import EvidenceSpan, EvidenceView
from backend.app.core.schemas import EvidenceItem, SourceLocation


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def quote_candidates(span):
    """Server-bound exact text segments selectable without reproducing TeX escapes."""
    source = span.model_dump(mode='json') if hasattr(span,'model_dump') else span
    text = source['text']
    if hashlib.sha256(text.encode()).hexdigest() != source['text_hash']:
        raise ValueError('Quote source text/hash mismatch')
    # A single PDF newline usually hard-wraps the same sentence. Keep its exact
    # bytes together; actual sentence/paragraph boundaries remain selectable.
    boundaries = [0,*[match.end() for match in re.finditer(r'\n{2,}|(?<=[.!?])\s+(?=[A-Z])',text)],len(text)]
    if len(boundaries) > 65:
        grouped = [0]
        for end in boundaries[1:]:
            if end - grouped[-1] >= 512:
                grouped.append(end)
        if grouped[-1] != len(text):
            grouped.append(len(text))
        boundaries = grouped
    candidates = []
    for start,end in zip(boundaries,boundaries[1:]):
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end-1].isspace():
            end -= 1
        while start < end:
            stop = min(end,start+2000)
            if stop < end:
                split = text.rfind(' ',start,stop)
                stop = split if split > start else stop
            quote = text[start:stop]
            binding = [source['owner_id'],source['paper_id'],source['source_version'],
                source['span_id'],source.get('parent_passage_id'),source['text_hash'],start,stop]
            candidates.append({'quote_id':f'q{len(candidates)+1}_'+digest(binding)[:8],'quote':quote,'start':start,'end':stop})
            start = stop
            while start < end and text[start].isspace():
                start += 1
    return candidates


def audit_quote_bindings(spans):
    """Short, stage-local wire handles for immutable full source selections."""
    bindings = {}
    for span in spans:
        source = span.model_dump(mode='json') if hasattr(span,'model_dump') else span
        for candidate in quote_candidates(source):
            bindings[f'e{len(bindings)+1}'] = dict(passage_id=source['parent_passage_id'],
                span_id=source['span_id'],quote_id=candidate['quote_id'])
    return bindings


def make_span(chunk, paper_id, owner_id, source_version, text=None):
    if chunk.paper_id != paper_id:
        raise ValueError('Evidence belongs to another paper')
    text = chunk.text if text is None else text
    if not text or not chunk.text.startswith(text) or chunk.offset_end - chunk.offset_start != len(chunk.text):
        raise ValueError('Invalid source text/offsets')
    text_hash = hashlib.sha256(text.encode()).hexdigest()
    span_hash = digest([owner_id,paper_id,source_version,chunk.parent_passage_id,
        chunk.offset_start,chunk.offset_start+len(text),text_hash])[:8]
    locator = (
        chunk.locator.model_copy(update={'paragraph_index': chunk.paragraph_order})
        if chunk.locator.paragraph_index is None
        else chunk.locator
    )
    return EvidenceSpan(span_id=f"sp_{span_hash}", paper_id=paper_id,owner_id=owner_id,
        source_version=source_version,parent_passage_id=chunk.parent_passage_id,offset_start=chunk.offset_start,
        offset_end=chunk.offset_start+len(text),text=text,text_hash=text_hash,locator=locator,
        fingerprint=chunk.fingerprint,section_id=chunk.section_id,section_path=chunk.section_path)


def _view(spans, truncated=False):
    parents = list(dict.fromkeys(s.parent_passage_id for s in spans))
    payload = [s.model_dump(mode='json') for s in spans]
    return EvidenceView(spans=spans,context_hash=digest(payload),parent_ids=parents,
                        token_estimate=len(canonical(payload).encode()),truncated=truncated)


def pack_evidence(items, *, chunks, paper_id, owner_id, source_version, config, previous=None,
                  with_equation_context=False, prioritize_equations=False):
    """Admit only retriever text that matches an owned indexed chunk, then pack it.

    Clipping creates a new span ID/hash before exposure. A different span of an
    existing parent counts as new evidence; duplicate or contained spans do not.
    """
    spans = list(previous.spans) if previous else []
    for span in spans:
        if (span.owner_id,span.paper_id,span.source_version) != (owner_id,paper_id,source_version):
            raise ValueError('Evidence scope/version mismatch')
    truncated = bool(previous and previous.truncated)
    candidates = []
    for item in items:
        if item.paper_id != paper_id:
            raise ValueError('Wrong paper in retrieval')
        match = next((c for c in chunks if c.parent_passage_id == item.parent_passage_id and
                      c.text == item.text and c.passage_id in item.contributing_chunks), None)
        if match is None:
            raise ValueError('Retrieved text is not an exact indexed source span')
        candidates.append(match)
    if with_equation_context:
        # Math definitions, displays, table/algorithm rows, and subsection continuations
        # are often split across adjacent PDF/HTML blocks. Add nearby exact source chunks
        # after ranked hits within the same limits.
        parents = {c.parent_passage_id for c in candidates} | {s.parent_passage_id for s in spans}
        related = []
        focus_hits = candidates[:3] if prioritize_equations else candidates[:6]
        for hit in focus_hits:
            has_math = ('$' in hit.text) or bool(re.search(r'[∆αβγθλσ∇∑∏∈≤≥≈≠→]|:=|\bEq\.?\s*\(?\d+|\bEquation\s*\(?\d+', hit.text))
            table_refs = set(re.findall(r'\b(?:table|algorithm|figure)\s+\d+', hit.text, re.I))
            is_table_body = ('|' in hit.text) or bool(table_refs) or bool(re.search(r'\.T\d+', hit.parent_passage_id or ''))
            is_section_lead = bool(
                re.match(r'^\s*\d+(?:\.\d+)+\s+\S|^\s*(?:abstract|limitations?|method|model|no additional inference)\b', hit.text, re.I)
                or re.search(r'\.p1(?:\.1)?$', hit.parent_passage_id or '')
                or (not hit.text.rstrip().endswith(('.', '!', '?')) and len(hit.text) > 80)
            )
            if not has_math and not is_table_body and not is_section_lead:
                continue
            def same_or_adjacent_page(chunk):
                if chunk.section_id == hit.section_id:
                    return True
                left = re.fullmatch(r'page_(\d+)', hit.section_id or '')
                right = re.fullmatch(r'page_(\d+)', chunk.section_id or '')
                return bool(left and right and abs(int(left[1])-int(right[1])) == 1
                            and abs(chunk.paragraph_order-hit.paragraph_order) <= 2)
            same_sec = sorted(
                (c for c in chunks if same_or_adjacent_page(c) and c.paragraph_order != hit.paragraph_order),
                key=lambda c: (
                    0 if (re.match(r'^\s*(?:Table|Algorithm|Figure)\s+\d+', c.text, re.I) or '|' in c.text) else 1,
                    abs(c.paragraph_order - hit.paragraph_order),
                    c.paragraph_order,
                ),
            )
            max_dist = 2 if (has_math or is_table_body or is_section_lead) else 1
            added_for_hit = 0
            for c in same_sec:
                if added_for_hit >= 2:
                    break
                delta = c.paragraph_order - hit.paragraph_order
                abs_d = abs(delta)
                if abs_d > max_dist:
                    continue
                match_math = has_math and (
                    '$' in c.text
                    or (abs_d == 1 and delta == 1)
                    or bool(re.search(r'[∆αβγθλσ∇∑∏∈≤≥≈≠→]|:=|\bEq\.?', c.text))
                )
                match_table = is_table_body and (
                    '|' in c.text
                    or any(ref.lower() in c.text.lower() for ref in table_refs)
                    or delta in (-2, -1, 1, 2)
                )
                match_section = (is_section_lead and delta in (1, 2)) or (
                    delta == -1 and len(c.text) < 120 and bool(re.match(r'^\s*\d+(?:\.\d+)+\b', c.text))
                )
                if match_math or match_table or match_section:
                    if c.parent_passage_id not in parents and (prioritize_equations or len(parents) < config.max_unique_parent_evidence):
                        related.append(c)
                        parents.add(c.parent_passage_id)
                        added_for_hit += 1
        # Bridge 1-paragraph gaps between already-retrieved chunks in the same section after expanding top focus hits.
        for idx_a in range(len(candidates)):
            ca = candidates[idx_a]
            for idx_b in range(idx_a + 1, len(candidates)):
                cb = candidates[idx_b]
                if ca.section_id == cb.section_id and abs(ca.paragraph_order - cb.paragraph_order) == 2:
                    mid_order = (ca.paragraph_order + cb.paragraph_order) // 2
                    for mid in chunks:
                        if mid.section_id == ca.section_id and mid.paragraph_order == mid_order and mid.parent_passage_id not in parents:
                            if prioritize_equations or len(parents) < config.max_unique_parent_evidence:
                                related.append(mid)
                                parents.add(mid.parent_passage_id)
        if prioritize_equations:
            candidates = [*candidates[:3], *related[:3], *candidates[3:]]
        elif related:
            candidates = [*candidates[:5], *related, *candidates[5:]]
        # Retrieval groups by parent. A split table can therefore lose the
        # header or final rows even after a second hit on the same parent.
        # Keep the ranked hit and admit its neighboring slices (always including
        # the header slice and subsequent rows in source order) under the
        # existing span/byte limits, without admitting a different paper.
        for hit in reversed(candidates[:6]):
            if '|' not in hit.text and not re.search(r'\.T\d+', hit.parent_passage_id or ''):
                continue
            siblings = sorted(
                (c for c in chunks if c.paper_id == paper_id
                 and c.parent_passage_id == hit.parent_passage_id
                 and c.passage_id != hit.passage_id),
                key=lambda c: c.offset_start,
            )
            if siblings and (hit.text.count('|') >= 4 or any(c.text.count('|') >= 4 for c in siblings)):
                # Prioritize the header slice (earliest offset) plus up to 5 additional slices
                # so wide multi-row result tables (e.g., 20 model-language rows) stay intact.
                selected_siblings = siblings[:6]
                pos = candidates.index(hit) + 1
                candidates[pos:pos] = selected_siblings
    def already_exposed(span):
        return any(s.parent_passage_id == span.parent_passage_id and s.offset_start <= span.offset_start and
                   s.offset_end >= span.offset_end and s.text[span.offset_start-s.offset_start:span.offset_end-s.offset_start] == span.text for s in spans)
    for chunk in candidates:
        span = make_span(chunk,paper_id,owner_id,source_version)
        if already_exposed(span):
            continue
        parents = {s.parent_passage_id for s in spans}
        if len(spans) >= config.max_spans or (span.parent_passage_id not in parents and len(parents) >= config.max_unique_parent_evidence):
            truncated = True
            continue
        if _view(spans+[span]).token_estimate > config.max_context_bytes:
            lo, hi = 0, len(chunk.text)
            while lo < hi:
                mid = (lo+hi+1)//2
                clipped = make_span(chunk,paper_id,owner_id,source_version,chunk.text[:mid])
                if _view(spans+[clipped]).token_estimate <= config.max_context_bytes:
                    lo = mid
                else:
                    hi = mid-1
            truncated = True
            if lo == 0:
                continue
            span = make_span(chunk,paper_id,owner_id,source_version,chunk.text[:lo])
        # Clipping must not turn an overlapping candidate into false new evidence.
        if already_exposed(span):
            continue
        spans.append(span)
    # Keep ranked parent order, source order within each parent.
    parents = list(dict.fromkeys(s.parent_passage_id for s in spans))
    spans.sort(key=lambda s:(parents.index(s.parent_passage_id),s.offset_start,s.offset_end))
    return _view(spans,truncated)


def full_paper_view(paragraphs, *, paper_id, owner_id, source_version, context_limit, output_reserve=0, prompt_tokens=0):
    """B0 receives ALL canonical text or is explicitly context-ineligible."""
    from backend.app.core.schemas import PassageChunk
    if not context_limit or not paragraphs or any(not p.text.strip() for p in paragraphs):
        raise ValueError('context_ineligible: missing full paper or configured context limit')
    spans = []
    for p in paragraphs:
        text = p.text
        chunk = PassageChunk(passage_id=p.id,parent_passage_id=p.id,paper_id=paper_id,section_id=p.section_id,
            section_path=p.section_path,paragraph_order=p.paragraph_order,text=text,
            locator=p.locator or SourceLocation(element_id=p.id),offset_start=0,offset_end=len(text),fingerprint=p.fingerprint)
        spans.append(make_span(chunk,paper_id,owner_id,source_version))
    view = _view(spans)
    if view.token_estimate + prompt_tokens + output_reserve > context_limit:
        raise ValueError('context_ineligible: full paper exceeds configured context admission')
    return view


def complete_source_view(chunks, ranked_view, *, paper_id, owner_id, source_version, config):
    """Admit the complete owned index only when it fits, with ranked parents first.

    This never clips a source or fetches another publication. Callers must also
    reserve model requests, reasoning, audits and remaining turn time.
    """
    parents=list(ranked_view.parent_ids)
    for chunk in chunks:
        if chunk.parent_passage_id not in parents:
            parents.append(chunk.parent_passage_id)
    if len(parents)>config.max_unique_parent_evidence or len(chunks)>config.max_spans:
        return None
    order={parent:index for index,parent in enumerate(parents)}
    spans=[make_span(chunk,paper_id,owner_id,source_version) for chunk in chunks]
    spans.sort(key=lambda s:(order[s.parent_passage_id],s.offset_start,s.offset_end))
    view=_view(spans,False)
    return view if view.token_estimate<=config.max_context_bytes else None


def view_evidence(view):
    result = []
    for parent in view.parent_ids:
        spans = [s for s in view.spans if s.parent_passage_id==parent]
        first = spans[0]
        result.append(EvidenceItem(passage_id=parent,parent_passage_id=parent,paper_id=first.paper_id,
            rank=len(result)+1,score=1,section_heading=first.section_path.split(' / ')[-1],section_path=first.section_path,
            text='\n[…]\n'.join(s.text for s in spans),locator=first.locator,
            contributing_chunks=[s.span_id for s in spans],fingerprint=first.fingerprint,section_id=first.section_id,
            source_type=first.source_type,source_title=first.source_title,source_url=first.source_url))
    return result


def merge_source_views(paper_view, supplemental_spans, *, config):
    """Merge already authenticated/API-fetched snapshots without weakening paper admission.

    Paper chunks still pass pack_evidence's exact owner/version checks. External
    abstracts are separate immutable source snapshots and never impersonate them.
    """
    # A selected comparison must get a chance to enter before one publication
    # consumes the parent/byte budget. Preserve relevance order within each
    # publication and admit one source span per publication on each pass.
    for span in supplemental_spans:
        if span.source_type not in {'external', 'comparison','calculation','attachment'}:
            raise ValueError('Invalid supplemental source type')
    groups = {}
    seen = set()
    for span in [*paper_view.spans, *supplemental_spans]:
        if span.span_id in seen:
            continue
        seen.add(span.span_id)
        groups.setdefault((span.source_type, span.paper_id), []).append(span)
    candidates = []
    for index in range(max((len(group) for group in groups.values()), default=0)):
        ordered = list(groups.items())
        if index>=1 and any(key[0]=='comparison' for key in groups):
            # Give each comparison its abstract/method coverage before optional
            # third+ hits from the already visible current paper consume slots.
            ordered.sort(key=lambda item:item[0][0]!='comparison')
        candidates.extend(group[index] for _,group in ordered if index < len(group))
    spans = []
    truncated = paper_view.truncated
    for span in candidates:
        if (len(spans) >= config.max_spans or len({s.parent_passage_id for s in spans}|{span.parent_passage_id}) > config.max_unique_parent_evidence
                or _view(spans+[span]).token_estimate > config.max_context_bytes):
            truncated = True
            continue
        spans.append(span)
    return _view(spans, truncated)


def retrieval_key(query, top_k, chunks, paper_id, config, request_id=None):
    return digest(dict(query=query,top_k=top_k,paper_id=paper_id,request_id=request_id,
        chunks=[c.model_dump(mode='json') for c in chunks],config=config.model_dump(mode='json')))
