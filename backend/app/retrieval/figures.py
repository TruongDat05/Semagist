"""Resolve explicit figure numbers without treating prose references as captions."""
import re

_REFERENCE = re.compile(r'\b(?:fig(?:ure)?s?\.?|images?|pictures?|ảnh|hình|sơ đồ)\s*(?:số\s*)?([sS]?\d+)(?!\d)', re.I)
_LABEL = re.compile(r'\b(?:Figure|Fig\.)\s*([sS]?\d+)\s*(?=[:.\s]|$)', re.I)


def requested_figures(question):
    return list(dict.fromkeys(m[1].upper() for m in _REFERENCE.finditer(question)))[:3]


def figure_number(chunk):
    label = chunk.locator.figure_label
    if label and (match := _LABEL.search(label)):
        return match[1].upper()
    # Older persisted indexes have caption text and HTML anchors, but no pixels.
    anchor = chunk.locator.element_id or chunk.parent_passage_id
    match = re.search(r'(?:^|[.\-_])F([sS]?\d+)$', anchor, re.I)
    if match:
        return match[1].upper()
    match = _LABEL.match(chunk.text)
    return match[1].upper() if match else None


def select_requested_figures(chunks, ranked, question):
    wanted = requested_figures(question)
    if not wanted:
        return ranked
    selected = [chunk for number in wanted for chunk in chunks if figure_number(chunk) == number]
    ids = {c.passage_id for c in selected}
    scores = {c.passage_id: score for c, score in ranked}
    return [(c, scores.get(c.passage_id, 0.0)) for c in selected] + [(c, score) for c, score in ranked if c.passage_id not in ids]
