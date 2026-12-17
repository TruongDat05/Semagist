"""Validate source bindings and deterministically release supported assertions.

A model verdict alone cannot establish correctness.
"""
import re
from backend.app.agent.schemas import AnswerBlock, RunState, VerificationReport
from backend.app.retrieval.context import digest, quote_candidates


def draft_hash(draft):
    return digest(draft.model_dump(mode='json'))


def _resolve_quote_candidate(quote_id, span):
    candidates = quote_candidates(span)
    exact = next((item for item in candidates if item['quote_id'] == quote_id), None)
    if exact is not None:
        return exact
    # Deep reasoning models occasionally shift the sequential q{N} prefix by one line,
    # omit the 8-hex hash suffix (e.g. "q6"), or echo a leading numeric table token ("q29_5.81").
    hash_match = re.fullmatch(r'q\d+_([0-9a-f]{8})', quote_id)
    if hash_match:
        by_hash = [item for item in candidates if item['quote_id'].endswith('_' + hash_match.group(1))]
        return by_hash[0] if len(by_hash) == 1 else None
    prefix_match = re.fullmatch(r'q(\d+)(?:_(?![0-9a-f]{8}$).+)?', quote_id)
    if prefix_match:
        prefix = f"q{prefix_match.group(1)}_"
        by_prefix = [item for item in candidates if item['quote_id'].startswith(prefix)]
        return by_prefix[0] if len(by_prefix) == 1 else None
    # Some audits put literal source text in the selection field. Treat this
    # exactly like a quote without offsets: one byte-exact occurrence in this
    # hash-checked span, never fuzzy text or a guessed/unknown q-number.
    if len(quote_id) >= 8 and span.text.count(quote_id) == 1:
        start = span.text.index(quote_id)
        return {'quote_id':None, 'quote':quote_id, 'start':start, 'end':start+len(quote_id)}
    return None


def validate_quote(quote, view):
    span = next((s for s in view.spans if s.span_id == quote.span_id), None)
    if quote.quote_id:
        candidate = _resolve_quote_candidate(quote.quote_id, span) if span else None
        if (candidate is None or span.parent_passage_id != quote.passage_id or
                quote.quote and quote.quote != candidate['quote'] or
                quote.start is not None and quote.start != candidate['start'] or
                quote.end is not None and quote.end != candidate['end']):
            raise ValueError('Quote selection does not match its bound source')
        quote.quote_id = candidate['quote_id']
        quote.quote,quote.start,quote.end = candidate['quote'],candidate['start'],candidate['end']
    if span is not None and (quote.start is None or quote.end is None):
        if span.text.count(quote.quote)!=1:
            raise ValueError('A quote without offsets must identify one exact source occurrence')
        start=span.text.index(quote.quote);end=start+len(quote.quote)
        if quote.start is not None and quote.start!=start or quote.end is not None and quote.end!=end:
            raise ValueError('Supplied quote offset conflicts with the exact source')
        quote.start,quote.end=start,end
    if (span is None or span.parent_passage_id != quote.passage_id or quote.end <= quote.start or
        quote.end > len(span.text) or span.text[quote.start:quote.end] != quote.quote):
        raise ValueError('Quote is not an exact substring in the exposed source view')
    return span


def validate_report(report, draft, view, frozen_aspects=None):
    report = VerificationReport.model_validate(report)
    if report.draft_hash != draft_hash(draft) or report.context_hash != view.context_hash:
        raise ValueError('Verification report binding mismatch')
    claims = {c.claim_id:c for c in draft.claims}
    assessments = {c.claim_id:c for c in report.claims}
    aspects = {a.aspect_id:a for a in report.aspects}
    if len(assessments)!=len(report.claims) or set(assessments)!=set(claims):
        raise ValueError('Missing, duplicate or unknown claim assessment')
    if len(aspects)!=len(report.aspects):
        raise ValueError('Duplicate question aspect')
    if frozen_aspects is not None and [(a.aspect_id,a.text) for a in report.aspects] != [(a.aspect_id,a.text) for a in frozen_aspects]:
        raise ValueError('Final audit changed frozen question aspects')
    # A model can label a claim supported while omitting its source. Preserve
    # other checked claims and mark this one unverified rather than accepting it.
    unbound = {a.claim_id for a in report.claims if a.verdict == 'supported' and not a.quotes}
    for assessment in report.claims:
        if assessment.claim_id in unbound:
            assessment.verdict = 'not_enough_evidence'
    for aspect in report.aspects:
        if unbound.intersection(aspect.claim_ids):
            aspect.answer_coverage = 'partial'
            aspect.missing_detail = aspect.missing_detail or 'A requested claim lacks a source binding.'
        if aspect.evidence_sufficiency == 'sufficient' and not aspect.quotes:
            aspect.evidence_sufficiency = 'insufficient'
    for assessment in report.claims:
        if len(set(assessment.aspect_ids))!=len(assessment.aspect_ids) or not set(assessment.aspect_ids)<=set(aspects):
            raise ValueError('Unknown/duplicate aspect binding')
        expected = {a.aspect_id for a in report.aspects if assessment.claim_id in a.claim_ids}
        if set(assessment.aspect_ids) != expected:
            raise ValueError('Inconsistent aspect/claim association')
        if assessment.verdict=='supported' and not assessment.quotes:
            raise ValueError('Supported claim lacks source bindings')
        for quote in assessment.quotes:
            validate_quote(quote,view)
    for aspect in report.aspects:
        if len(set(aspect.claim_ids))!=len(aspect.claim_ids) or not set(aspect.claim_ids)<=set(claims):
            raise ValueError('Unknown/duplicate claim in aspect')
        if aspect.evidence_sufficiency=='sufficient' and not aspect.quotes:
            raise ValueError('Sufficient aspect lacks source quotes')
        if aspect.answer_coverage=='complete' and not aspect.claim_ids:
            raise ValueError('Complete aspect lacks answering claims')
        for quote in aspect.quotes:
            validate_quote(quote,view)
    if frozen_aspects is not None and report.recovery_queries:
        raise ValueError('Final audit may not request another recovery')
    return report


PROPOSAL_LABELS = {
    'vi': '**Đề xuất nghiên cứu (chưa kiểm chứng):** ',
    'en': '**Research proposal (untested):** ',
    'fr': '**Proposition de recherche (non testée) :** ',
    'de': '**Forschungsvorschlag (ungetestet):** ',
    'zh': '**研究建议（未经验证）：** ',
    'es': '**Propuesta de investigación (no probada):** ',
}


def labelled_proposal(text, language):
    # Models occasionally repeat the server's label or add a second marker.
    marker = re.compile(r'^(?:\*\*)?(?:\[UNTESTED PROPOSAL\]|Research proposal \(untested\):|'
        r'Đề xuất nghiên cứu \(chưa kiểm chứng\):|Proposition de recherche \(non testée\)\s*:)(?:\*\*)?\s*',re.I)
    text = text.lstrip()
    while marker.match(text):
        text = marker.sub('',text,count=1)
    return PROPOSAL_LABELS.get(language,PROPOSAL_LABELS['en'])+text


def release_supported(draft, report, view, *, allow_proposals=False, language='en'):
    """Release checked facts and explicitly requested, labelled proposals.

    Quotes establish a proposal's motivation, never its predicted outcome.
    """
    # A checked premise can motivate an idea without directly answering an aspect.
    # Other disconnected background claims are omitted, not counted as coverage.
    basis_ids = {cid for c in draft.claims if c.kind=='proposal' for cid in c.basis_claim_ids}
    kept = {a.claim_id:a for a in report.claims if a.verdict=='supported' and
            (a.aspect_ids or a.claim_id in basis_ids)}
    findings = {c.claim_id for c in draft.claims if c.kind=='finding' and c.claim_id in kept}
    for claim in draft.claims:
        if claim.kind=='proposal' and claim.claim_id in kept:
            if not allow_proposals or not set(claim.basis_claim_ids)<=findings:
                kept.pop(claim.claim_id)
                continue
    blocks = [AnswerBlock(
        text=labelled_proposal(c.text,language) if c.kind=='proposal' else c.text,
        kind=c.kind,
        evidence_ids=list(dict.fromkeys(
            [q.passage_id for q in kept[c.claim_id].quotes] +
            [q.passage_id for cid in c.basis_claim_ids for q in kept[cid].quotes])))
        for c in draft.claims if c.claim_id in kept]
    missing = [a.missing_detail or a.text for a in report.aspects if a.answer_coverage!='complete' or
               a.evidence_sufficiency!='sufficient' or not a.claim_ids or not set(a.claim_ids)<=set(kept)]
    if report.aspects and all(a.evidence_sufficiency == 'insufficient' for a in report.aspects):
        limitation = _localized_abstention_message(language) + (' ' + '; '.join(missing) if missing else '')
        return RunState.EVIDENCE_ONLY, [AnswerBlock(text=limitation)], 'abstained', missing, limitation
    if not blocks:
        return RunState.EVIDENCE_ONLY, [], 'abstained', missing, 'Not enough evidence was found in the passages checked to answer this question.'
    if missing:
        return RunState.PARTIAL, blocks, 'partial', missing, 'Not enough checked evidence to answer: '+ '; '.join(missing)
    return RunState.COMPLETED, blocks, 'answered', [], None


def valid_recovery_queries(report, draft, view, question):
    """Fail closed on invalid targets or invented numerical search premises.

    Neutral wording is also a prompt contract; this guard cannot establish the
    semantics of arbitrary natural language. Queries only search the same paper.
    """
    bad_aspects = {a.aspect_id for a in report.aspects if a.evidence_sufficiency=='insufficient' or a.answer_coverage!='complete'}
    bad_claims = {c.claim_id for c in report.claims if c.verdict!='supported'}
    allowed_numbers = set(re.findall(r'\d+(?:\.\d+)?', question+' '+ ' '.join(s.text for s in view.spans)))
    seen, seen_text, queries = set(), set(), []
    for q in report.recovery_queries:
        if q.query_id in seen or ' '.join(q.query.lower().split()) in seen_text or not q.query.strip() or not (q.target_aspect_ids or q.target_claim_ids):
            continue
        if not set(q.target_aspect_ids)<=set(a.aspect_id for a in report.aspects) or not set(q.target_claim_ids)<=set(c.claim_id for c in draft.claims):
            continue
        # An audit may mention a supported premise alongside a missing aspect.
        # Keep only unresolved, known targets; the premise does not invalidate
        # the neutral same-paper search. Unknown targets remain rejected.
        targets = dict(target_aspect_ids=[a for a in q.target_aspect_ids if a in bad_aspects],
                       target_claim_ids=[c for c in q.target_claim_ids if c in bad_claims])
        if not any(targets.values()):
            continue
        if not set(re.findall(r'\d+(?:\.\d+)?',q.query))<=allowed_numbers:
            continue
        seen.add(q.query_id)
        seen_text.add(' '.join(q.query.lower().split()))
        queries.append(q.model_copy(update=targets))
    return queries


def _discloses_missing_evidence(text: str) -> bool:
    """Detect explicit missing-evidence or abstention statements after stripping Markdown emphasis."""
    plain = re.sub(r'[*_`]+', '', text or '').lower()
    # An omitted premise in a task or model response can itself be the
    # reported finding. Exclude only those constructions, not the rest of
    # the sentence: a genuine gap can follow immediately after them.
    plain = re.sub(
        r'\b(?:đề bài|tác vụ|đề toán|câu hỏi|prompt|checklist|mô hình|người giải)\s+'
        r'không\s+(?:nêu|đề cập|cung cấp)\b'
        r'|\b(?:tiền đề|giả định|điều kiện)\s+không (?:được )?nêu\b'
        r'|\b(?:bài này|bài báo|nghiên cứu|tác giả) không tìm thấy bằng chứng (?:rằng|cho thấy)\b'
        r'|\b(?:mà|nhưng)\s+không nêu (?:rõ )?(?:rằng )?(?:giả định|tiền đề)\b',
        ' ', plain,
    )
    patterns = (
        r'\b(?:does|do|did)\s+not\s+(?:report|state|specify|mention|include|provide|evaluate|disclose|contain|name|identify|crown)\b',
        r'\b(?:is|are|was|were)\s+not\s+(?:reported|stated|specified|mentioned|provided|included|present|disclosed|available|measured)\b',
        r'\b(?:reports?|contains?|provides?|includes?|gives?)\s+no\b',
        r'\bnot\s+enough\s+(?:checked\s+)?evidence\b',
        r'\bno\s+(?:evidence|mention|results?|data)\s+(?:was\s+found|is\s+reported|in\s+the\s+(?:provided|supplied)\s+passages)\b',
        r'\bcannot\s+(?:be\s+)?(?:determined|verified|answered|given|established|establish|name|determine)\b',
        r'không\s+(?:báo\s+cáo|nêu|đề\s+cập|cung\s+cấp|có\s+thông\s+tin|có\s+bằng\s+chứng|đủ\s+bằng\s+chứng|tìm\s+thấy|ghi\s+nhận)',
        r'bài\s+báo\s+không\s+(?:cho biết|đo lường|đánh giá|công bố|chỉ rõ)\b|không\s+được\s+(?:báo\s+cáo|nêu|đề\s+cập|đánh\s+giá|công\s+bố)|không\s+thể\s+(?:xác\s+định|kết\s+luận|nêu|trả\s+lời)',
    )
    return any(re.search(pattern, plain) for pattern in patterns)


def _localized_abstention_message(language: str, *, empty_view: bool = False) -> str:
    if empty_view:
        return {
            'vi': 'Không tìm thấy đủ đoạn bằng chứng liên quan trong các nguồn đã kiểm tra để trả lời câu hỏi này.',
            'fr': 'Aucun passage pertinent suffisant n’a été trouvé dans les sources vérifiées pour répondre à cette question.',
            'de': 'In den geprüften Quellen wurden nicht genügend relevante Passagen zur Beantwortung dieser Frage gefunden.',
            'zh': '在已检索的文献段落中未找到足够的相关证据来回答该问题。',
            'es': 'No se encontraron suficientes pasajes relevantes en las fuentes verificadas para responder a esta pregunta.',
        }.get(language, 'Not enough evidence was found in the passages checked to answer this question.')
    return {
        'vi': 'Các đoạn trích đã kiểm tra không chứa đủ bằng chứng cho phần thông tin được hỏi; hãy đối chiếu trực tiếp nguồn bên dưới.',
        'fr': 'Les passages vérifiés ne contiennent pas les informations demandées.',
        'de': 'Die geprüften Passagen enthalten nicht die angeforderten Informationen.',
        'zh': '已核对的段落中未包含所询问的具体信息。',
        'es': 'Los pasajes verificados no contienen la información solicitada.',
    }.get(language, 'Not enough evidence was found in the passages checked to answer this question.')


_AMBIGUOUS_LATEX_COMMANDS = frozenset({
    'beta', 'bar', 'bm', 'bf', 'big', 'Big', 'bigg', 'Bigg', 'binom', 'bot', 'bullet', 'begin', 'bmod',
    'frac', 'forall', 'flat', 'fbox',
    'nabla', 'neq', 'ne', 'nu', 'norm', 'notin', 'not', 'ni', 'neg', 'nexists',
    'rho', 'rightarrow', 'Rightarrow', 'right', 'rangle', 'rceil', 'rfloor', 'rm', 'ref',
    'tau', 'theta', 'Theta', 'times', 'tilde', 'to', 'text', 'textbf', 'textit', 'top', 'triangle', 'tanh', 'tfrac',
})
_JSON_BACKSLASH_WORD_RE = re.compile(r'(\\+)([a-zA-Z]+)')


def _repair_json_latex_escapes(raw_json: str) -> str:
    """Protect unescaped LaTeX backslashes (e.g. \\beta, \\tau, \\frac, \\alpha) before json.loads.

    Preserves legitimate JSON escapes (\\n, \\t, \\r, \\uXXXX) while preventing
    LaTeX commands like \\beta from decoding into ASCII backspace (\\x08) + 'eta'.
    """
    def _replace(match: re.Match) -> str:
        slashes, word = match.group(1), match.group(2)
        if len(slashes) % 2 == 0:
            return match.group(0)
        first = word[0]
        if first in ('b', 'f', 'n', 'r', 't'):
            if word in _AMBIGUOUS_LATEX_COMMANDS:
                return slashes + '\\' + word
            return match.group(0)
        if first == 'u' and len(word) >= 5 and re.fullmatch(r'u[0-9a-fA-F]{4}.*', word):
            return match.group(0)
        return slashes + '\\' + word

    return _JSON_BACKSLASH_WORD_RE.sub(_replace, raw_json)


def _discloses_missing_from_checked_context(text: str) -> bool:
    """Detect explicit admissions anywhere in the answer that checked/provided passages omit requested material."""
    plain = re.sub(r'[*_`]+', '', text or '').lower()
    patterns = (
        r'\b(?:provided|supplied|retrieved|checked|available)\s+(?:text|passages?|excerpts?|sources?)\s+'
        r'(?:does|do)\s+not\s+(?:include|contain|provide|report|show|give|state|specify|spell\s+out|detail|present)\b',
        r'\bnot\s+(?:included|present|shown|given|provided|found|spelled\s+out|detailed)\s+in\s+the\s+'
        r'(?:provided|supplied|retrieved|checked|available)\s+(?:text|passages?|excerpts?|sources?)\b',
        r'(?:các\s+)?đoạn\s+(?:trích|nguồn|văn)\s+(?:được\s+cung\s+cấp|đã\s+kiểm\s+tra|hiện\s+có)\s+'
        r'không\s+(?:chứa|có|nêu|bao\s+gồm|cung\s+cấp|báo\s+cáo|trình\s+bày)',
    )
    return any(re.search(p, plain) for p in patterns)


def _strip_trailing_control_tags(raw_text: str) -> tuple[str, list[str], str | None, list[str]]:
    """Strip trailing <follow_ups> and <answer_meta> blocks conservatively in either order."""
    import json

    text = (raw_text or '').strip()
    follow_ups: list[str] = []
    meta_disposition: str | None = None
    meta_missing: list[str] = []

    for _ in range(2):
        fu_match = re.search(r'<follow_ups>\s*(\[[\s\S]*?\])\s*</follow_ups>\s*$', text)
        if fu_match:
            text = text[:fu_match.start()].strip()
            raw_fu = fu_match.group(1)
            parsed_fu = None
            for candidate in (_repair_json_latex_escapes(raw_fu), raw_fu):
                try:
                    parsed_fu = json.loads(candidate)
                    break
                except Exception:
                    continue
            if isinstance(parsed_fu, list):
                follow_ups = [
                    re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(item)).strip()
                    for item in parsed_fu
                    if isinstance(item, str) and 4 <= len(str(item).strip()) <= 240
                ][:3]
            else:
                follow_ups = []
            continue
        am_match = re.search(r'<answer_meta>\s*(\{[\s\S]*?\})\s*</answer_meta>\s*$', text)
        if am_match:
            text = text[:am_match.start()].strip()
            raw_am = am_match.group(1)
            parsed_meta = None
            for candidate in (_repair_json_latex_escapes(raw_am), raw_am):
                try:
                    parsed_meta = json.loads(candidate)
                    break
                except Exception:
                    continue
            if isinstance(parsed_meta, dict):
                disp = parsed_meta.get('disposition')
                if disp in {'answered', 'partial', 'abstained'}:
                    meta_disposition = disp
                raw_missing = parsed_meta.get('missing_details')
                if isinstance(raw_missing, list):
                    meta_missing = [
                        re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(x)).strip()[:160]
                        for x in raw_missing
                        if isinstance(x, str) and x.strip()
                    ][:6]
            else:
                meta_disposition = None
                meta_missing = []
            continue
        break

    # Strip any truncated/dangling trailing control tags defensively
    text = re.sub(r'<(?:follow_ups|answer_meta)>[\s\S]*$', '', text).strip()
    return text, follow_ups, meta_disposition, meta_missing


def _bind_exact_sources(text, slots, view):
    """Rebind only verbatim quotes or complete formulas within the same paper."""
    papers = [s for s in view.spans if getattr(s, 'source_type', None) == 'paper']
    by_id = {s.parent_passage_id: s.paper_id for s in papers if hasattr(s, 'parent_passage_id')}

    def repair(m):
        old = m['id']
        if old not in by_id or not by_id[old]:
            return m[0]
        if m['slot']:
            index = int(m['slot'])
            if index >= len(slots) or slots[index].startswith('`'):
                return m[0]
            formula = slots[index]
            formula = formula.strip('$') if formula.startswith('$') else formula[2:-2]
            needle = re.sub(r'\s+', '', formula)
            if len(needle) < 7 or '=' not in needle:
                return m[0]
            def matches(body):
                return (re.sub(r'\s+', '', body).strip('$') == needle
                        or any(re.sub(r'\s+', '', eq) == needle
                               for eq in re.findall(r'[$]{1,2}([^$]+)[$]{1,2}', body)))
        else:
            def matches(body):
                return m['quote'] in body
        ids = {s.parent_passage_id for s in papers
               if getattr(s, 'paper_id', None) == by_id[old] and matches(s.text)}
        if len(ids) != 1:
            return m[0]
        return m[0][:m.start('id')-m.start()] + ids.pop() + ']'

    return re.sub(r'(?:@@PROTECTED_(?P<slot>\d{1,6})@@|[“"](?P<quote>[^”"\n]{24,500})[”"])'
                  r'\s*(?:Source:|Nguồn:)?\s*\[(?P<id>[\w.-]+)\](?!\()', repair, text)


def _check_row_summary(text, slots):
    """Rebuild an explicit reversed grouping immediately after a comparison table."""
    def plain(value):
        def unmask(m):
            index = int(m[1])
            return slots[index] if index < len(slots) else m[0]
        return re.sub(r'@@PROTECTED_(\d{1,6})@@', unmask, value).strip(' *`$')

    def correct(match):
        groups = {}
        labels = {}
        for row in match['table'].splitlines()[2:]:
            cells = [plain(c.strip()) for c in row.strip().strip('|').split('|')]
            name = cells[0]
            winners = [re.fullmatch(r'([\w.-]+)\s*>\s*([\w.-]+)', cell) for cell in cells[1:]]
            winners = [m.groups() for m in winners if m]
            if len(winners) != 1 or not re.fullmatch(r'[\w -]{2,50}', name) or name in labels:
                return match[0]
            labels[name] = winners[0]
            groups.setdefault(winners[0], []).append(name)
        if len(groups) != 2 or tuple(groups)[0] != tuple(groups)[1][::-1]:
            return match[0]
        sentence = plain(match['summary'])
        if re.search(r'\b(?:except|excluding|ngoại trừ|trừ|không|not|if|nếu)\b', sentence, re.I):
            return match[0]
        directions = re.findall(r'([\w.-]+)\s*>\s*([\w-]+)', sentence)
        if len(directions) != 1 or directions[0] not in groups:
            return match[0]
        if not any(re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', sentence, re.I)
                   for name, winner in labels.items() if winner != directions[0]):
            return match[0]
        summary = '; '.join(f'{a} > {b}: {", ".join(names)}' for (a,b), names in groups.items())
        refs = re.findall(r'\[[\w.-]+\]', match['summary'])
        return match['table'] + '\n' + summary + (' ' + ' '.join(refs) if refs else '') + '.'

    return re.sub(r'(?P<table>^\|[^\n]+\|\n\|[ :|-]+\|\n(?:\|[^\n]+\|\n){2,})'
                  r'\n?(?P<summary>[^|#\n.!?]{1,260}(?:\.[\w\]]+)*[.!?]?(?=\s|$))',
                  correct, text, flags=re.M)


def _clean_vietnamese(text):
    text = re.sub(r'\bhayhay\b', 'hay', text)
    text = re.sub(r'(:\*\*)(?=\w)', r'\1 ', text)
    # Explicit integer counts can use grouped thousands. Leave ambiguous decimals alone.
    text = re.sub(r'(?<![\w.,/])[1-9]\d{0,2}(?:,\d{3})+(?=\s+(?:tokens?|mẫu|tham số|hàng|bản ghi)\b)',
                  lambda m: m[0].replace(',', ' '), text)
    # Only unambiguous grouped decimals. Bare 1,234 may be a fractional value.
    return re.sub(r'(?<![\w.,/])\d{1,3}(?:,\d{3})+\.\d+(?!\w|\.\d)',
                  lambda m: m[0].replace(',', ' ').replace('.', ','), text)


_RECOMMENDATION = (r'(?:#{1,5}\s+)?(?:\*\*)?(?:khuyến nghị|đề xuất(?: của tôi)?[:：]|'
                   r'tôi đề xuất|mình đề xuất|recommendations?\b|I (?:recommend|propose)\b|'
                   r'proposed experiment\b|thí nghiệm đề xuất)')


def verify_streamed_markdown(raw_text: str, view, *, allow_proposals: bool = False,
                             language: str = 'en', question: str = ''):
    """Deterministically verify inline [passage_id] citations and external URLs in streamed Markdown.

    Strips <follow_ups>/<answer_meta>, removes unverified citation tokens outside math blocks,
    unlinks unverified external URLs, preserves multi-line display equations, and segments into AnswerBlocks.
    """
    from urllib.parse import urlsplit

    text, follow_ups, meta_disposition, meta_missing = _strip_trailing_control_tags(raw_text)

    valid_ids = set(view.parent_ids)
    allowed_urls = {
        s.source_url.strip()
        for s in view.spans
        if getattr(s, 'source_url', None)
    }
    allowed_hosts = {urlsplit(u).netloc.lower() for u in allowed_urls if urlsplit(u).netloc}
    # Permit only exact public repository links present in the paper text.
    for span in view.spans:
        if getattr(span, 'source_type', None) == 'paper':
            allowed_urls.update(re.findall(
                r'https://github\.com/[\w.-]+/[\w.-]*[\w-](?=[.,;:]?(?:\s|$|[)\]]))',
                span.text,
            ))

    # Mask fenced code and math blocks (including equation/align environments) before citation checks and paragraph splitting
    protected_slots: list[str] = []

    def _mask_protected(m):
        idx = len(protected_slots)
        protected_slots.append(m.group(0))
        return f"@@PROTECTED_{idx}@@"

    masked = re.sub(
        r'```[\s\S]*?```|`[^`\n]+`|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\begin\{(?:equation|align|gather)\*?\}[\s\S]*?\\end\{(?:equation|align|gather)\*?\}|\\\([\s\S]*?\\\)|(?<!\$)\$[^$\n]+?\$(?!\$)',
        _mask_protected,
        text,
    )

    masked = _check_row_summary(masked, protected_slots)
    masked = _bind_exact_sources(masked, protected_slots, view)
    if language == 'vi':
        # Preserve citation identifiers, URLs and direct quotations byte for byte here.
        masked = ''.join(part if i % 2 else _clean_vietnamese(part)
                         for i, part in enumerate(re.split(r'(https?://\S+|\[[\w.-]+\]|“[^”\n]+”)', masked)))
    masked = re.sub(r'(?<=[.!?])\s+(?=' + _RECOMMENDATION + r')', '\n\n', masked, flags=re.I)

    # Verify Markdown links [Title](url) against view URLs
    def _check_link(m):
        label, url = m.group(1), m.group(2).strip()
        if url in allowed_urls:
            return m.group(0)
        host = urlsplit(url).netloc.lower()
        if url.startswith('https://arxiv.org/') and any(
            (s.paper_id or '').removeprefix('arxiv:') in url for s in view.spans
        ):
            return m.group(0)
        if host and host in allowed_hosts and any(url.startswith(u.split('#')[0]) for u in allowed_urls):
            return m.group(0)
        return label

    masked = re.sub(r'\[([^\]]+)\]\((https?://[^)\s]+)\)', _check_link, masked)

    # Validate [id] citation tokens (ignore markdown links already handled or reference labels followed by '(')
    def _check_cite(m):
        token = m.group(1)
        if token in valid_ids:
            return m.group(0)
        # Strip unverified non-numeric citation-like tokens
        if re.fullmatch(r'(?:ext_|cmp_|calc_|S\d|p\d|mem_|profile_|[A-Za-z0-9_.-]{3,40})', token):
            return ''
        return m.group(0)

    masked = re.sub(r'\[([A-Za-z0-9_.-]+)\](?!\()', _check_cite, masked)
    # Clean stray double spaces left by stripped tokens
    masked = re.sub(r' +([.,;:])', r'\1', masked)
    masked = re.sub(r' {2,}', ' ', masked)

    cleaned_text = masked.strip()
    if not cleaned_text:
        return (
            RunState.EVIDENCE_ONLY,
            [],
            'abstained',
            'Not enough evidence was found in the passages checked to answer this question.',
            follow_ups,
            [],
        )

    def _unmask(value: str) -> str:
        return re.sub(r'@@PROTECTED_(\d{1,6})@@',
                      lambda m: protected_slots[int(m[1])] if int(m[1]) < len(protected_slots) else m[0], value)

    # Segment on double newlines while protected math/code blocks remain atomic
    raw_sections = re.split(r'\n{2,}', cleaned_text)
    merged_sections: list[str] = []
    heading_only_re = re.compile(r'^(?:#{1,6}\s+[^\n]+(?:\n+#{1,6}\s+[^\n]+)*|---)$')
    math_token_only_re = re.compile(r'^(?:@@PROTECTED_\d+@@(?:\s*(?:Nguồn|Source)\s*:\s*\[[^\]]+\])?|(?:Nguồn|Source)\s*:\s*\[[^\]]+\])$', re.I)
    table_source_re = re.compile(
        r'(?:nguồn(?: số liệu| dữ liệu)?(?: và KTC)?|sources?|data sources?)\s*:\s*'
        r'\[[\w.-]+\](?:\s*[,;]?\s*\[[\w.-]+\])*\.?', re.I,
    )
    for sec in raw_sections:
        part = sec.strip()
        if not part:
            continue
        if merged_sections and heading_only_re.fullmatch(merged_sections[-1]):
            merged_sections[-1] = merged_sections[-1] + '\n\n' + part
        elif (merged_sections and table_source_re.fullmatch(part)
              and re.search(r'(?m)^\|?\s*:?-{3,}:?\s*\|\s*:?-{3,}', merged_sections[-1])):
            # A labelled source line belongs to the preceding Markdown table.
            merged_sections[-1] += '\n\n' + part
        elif merged_sections and math_token_only_re.fullmatch(part):
            # Keep standalone display equations and trailing source lines attached to their preceding claim/context.
            merged_sections[-1] = merged_sections[-1] + '\n\n' + part
        else:
            merged_sections.append(part)
    # Collect bindings while formulas and code are still masked.

    blocks: list[AnswerBlock] = []
    all_cited: list[str] = []
    in_proposal_section = False
    proposal_enter_re = re.compile(
        r'(?:research proposal|untested hypothesis|đề xuất nghiên cứu|giả thuyết chưa kiểm chứng|proposition de recherche|experimental design|ablation\s*&\s*falsification)',
        re.I,
    )
    grounded_exit_re = re.compile(
        r'^(?:#{1,4}\s+.*(?:grounded premise|closest precedent|finding|tiền đề|bối cảnh|references|phạm vi bằng chứng|limitations|scope caveat|lưu ý)|'
        r'\*{0,2}(?:lưu ý|note\s*:|novelty\s+note|scope\s+caveat))',
        re.I,
    )
    proposal_open_re = re.compile(
        r'^(?:#{1,4}\s+.*(?:proposal|direction|hướng\s+\d+|đề\s+xuất)|'
        r'\*{0,2}(?:research proposal|untested proposal|đề xuất nghiên cứu|proposition de recherche))',
        re.I,
    )
    for sec in merged_sections:
        # Extract valid inline citations in order of appearance
        cids = [cid for cid in re.findall(r'\[([A-Za-z0-9_.-]+)\](?!\()', sec) if cid in valid_ids]
        unique_cids = list(dict.fromkeys(cids))
        for cid in unique_cids:
            if cid not in all_cited:
                all_cited.append(cid)

        sec = _unmask(sec)
        stripped_sec = sec.strip()
        exited_to_grounded = bool(grounded_exit_re.match(stripped_sec))
        if allow_proposals:
            if exited_to_grounded:
                in_proposal_section = False
            elif proposal_enter_re.search(sec) or proposal_open_re.match(stripped_sec):
                in_proposal_section = True
        else:
            in_proposal_section = False

        is_proposal = bool(
            allow_proposals
            and not exited_to_grounded
            and (
                in_proposal_section
                or proposal_open_re.match(stripped_sec)
            )
        )
        if re.match(_RECOMMENDATION, stripped_sec, re.I):
            is_proposal = True
        is_derivation = bool(
            not is_proposal
            and (
                '$$' in sec
                or r'\[' in sec
                or r'\begin{equation' in sec
                or r'\begin{align' in sec
                or re.search(r'\b(?:proof|derive|derivation|shape|variance|gradient|softmax)\b', sec, re.I)
            )
        )
        kind = 'proposal' if is_proposal else 'derivation' if is_derivation else 'finding'
        block_text = labelled_proposal(sec, language) if is_proposal and re.match(r'^(?:\*\*)?(?:Research proposal|Đề xuất|Proposition)', sec, re.I) else sec
        blocks.append(AnswerBlock(text=block_text, evidence_ids=unique_cids, kind=kind))

    if not blocks:
        msg = _localized_abstention_message(language, empty_view=True)
        return (
            RunState.EVIDENCE_ONLY,
            [],
            'abstained',
            msg,
            [],
            [],
        )

    opening = blocks[0].text
    if (allow_proposals and all_cited and any(b.kind == 'proposal' for b in blocks)
            and not re.search(r'đã báo cáo|đã đo|số liệu thực tế|reported results|measured results', question, re.I)):
        opening = re.sub(
            r'(?:không (?:báo cáo|cung cấp)|chưa có) (?:số liệu|kết quả)(?: thực nghiệm)? '
            r'(?:cho|của) (?:đề xuất|thí nghiệm|phương án) (?:mới|này)'
            r'|(?:does not report|provides no) (?:experimental )?results for (?:this|the) (?:new|proposed) experiment'
            r'|results for (?:this|the) proposed experiment are not (?:available|reported)',
            '', opening, flags=re.I)
    # A cited null result can explain why a comparison is inconclusive.
    # Remove only the inference clause, keeping independent omissions visible.
    if (blocks[0].evidence_ids and meta_disposition in (None, 'answered') and not meta_missing
            and re.search(r'\b(?:vì sao|tại sao|giải thích|why|explain)\b', question, re.I)):
        opening = re.sub(
            r'((?:khoảng tin cậy|KTC|confidence intervals?|CIs?)\b[^.!?\n]{0,100}?'
            r'(?:chứa|bao gồm|includes?|contains?|cross(?:es)?)\s+(?:0|zero)\b'
            r'[,; ]+(?:nên |so |thus )?)'
            r'(?:không thể kết luận|cannot (?:conclude|establish))\b'
            r'(?=[^.!?\n]{0,90}\b(?:vượt|hơn|bằng|tương đương|superiority|equivalence|better|outperforms?)\b)',
            r'\1', opening, flags=re.I,
        )
    first_missing = _discloses_missing_evidence(opening)
    # A stated research gap motivates a proposed experiment. It does not
    # establish missing *requested results* when the task is a proposal.
    if (allow_proposals and meta_disposition == 'answered' and not meta_missing
            and re.match(r'(?:hãy |please )?(?:thiết kế|đề xuất|design|propose)\b', question.strip(), re.I)
            and not re.search(r'(?:đã báo cáo|đã đo|kết quả của|số liệu|reported|measured|existing results)',
                              question, re.I)
            and blocks[0].evidence_ids and any(b.kind == 'proposal' for b in blocks)
            and re.search(r'(?:chưa có|không báo cáo|no prior|no published).{0,45}'
                          r'(?:thí nghiệm|nghiên cứu|experiment|study)', blocks[0].text, re.I)):
        remainder = re.sub(
            r'[^.!?\n]*(?:chưa có|không báo cáo|no prior|no published)[^.!?\n]{0,45}'
            r'(?:thí nghiệm|nghiên cứu|experiment|study)[^.!?\n]*', '', blocks[0].text, count=1, flags=re.I,
        )
        first_missing = _discloses_missing_evidence(remainder)
    any_missing = first_missing or _discloses_missing_evidence(cleaned_text)
    fenced_only_re = re.compile(r'^(?:`{3,}|~{3,})[^\n]*\n[\s\S]*\n(?:`{3,}|~{3,})\s*$')
    non_heading_blocks = [
        b for b in blocks
        if not heading_only_re.fullmatch(b.text.strip()) and not fenced_only_re.fullmatch(b.text.strip())
    ]
    finding_blocks = [b for b in non_heading_blocks if b.kind == 'finding']
    uncited_findings = sum(1 for b in finding_blocks if not b.evidence_ids)
    meta_gap_note = '; '.join(meta_missing[:2]) if meta_missing else ''

    # Conservative self-report handling: abstained only triggers when evidence/content is consistent with missing info,
    # and meta='answered' can NEVER override disclosed missing evidence or missing citations.
    if meta_disposition == 'abstained' and (any_missing or not all_cited or not view.parent_ids):
        msg = meta_gap_note or _localized_abstention_message(language)
        return RunState.EVIDENCE_ONLY, blocks, 'abstained', msg, [], all_cited

    if not all_cited:
        if any_missing or meta_disposition in {'partial', 'abstained'}:
            msg = meta_gap_note or _localized_abstention_message(language)
            return RunState.PARTIAL, blocks, 'partial', msg, follow_ups, []
        if view.parent_ids:
            msg = {
                'vi': 'Chưa gắn được trích dẫn đoạn nguồn xác thực cho câu trả lời này; cần kiểm tra lại nguồn.',
                'fr': 'Aucune citation de passage vérifiée n’a été rattachée à cette réponse.',
            }.get(language, 'No verified passage citations were attached to this response; verify details against the retrieved passages.')
            return RunState.PARTIAL, blocks, 'partial', msg, follow_ups, []
        return RunState.COMPLETED, blocks, 'answered', None, follow_ups, []

    context_missing = _discloses_missing_from_checked_context(cleaned_text)
    if first_missing or context_missing or meta_disposition == 'partial':
        msg = meta_gap_note or {
            'vi': 'Một phần thông tin được hỏi không có trong các đoạn trích đã kiểm tra (đã nêu rõ phần thiếu và phần có bằng chứng).',
            'fr': 'Une partie des informations demandées est absente des passages vérifiés.',
        }.get(language, 'Requested details were missing or unreported in the checked passages; uncertainty is noted above.')
        return RunState.PARTIAL, blocks, 'partial', msg, follow_ups, all_cited

    if len(finding_blocks) >= 3 and uncited_findings > len(finding_blocks) / 2:
        msg = {
            'vi': 'Một số đoạn giải thích chưa gắn trực tiếp mã trích dẫn nguồn; xem các đoạn đã kiểm chứng ở phần Tham khảo.',
            'fr': 'Certains paragraphes factuels ne comportent pas de citation directe.',
        }.get(language, 'Some factual blocks do not carry inline passage citations; verify against the cited sources.')
        return RunState.PARTIAL, blocks, 'partial', msg, follow_ups, all_cited

    return RunState.COMPLETED, blocks, 'answered', None, follow_ups, all_cited
