"""Load QASPER v0.3 and map evidence to original paragraphs.

Verify the dataset revision, checksum, and official splits from the
manifest. Convert each paper to the shared Paper and Passage types.

Keep EvidenceLabel and each valid reference set for the evaluator.
Record ambiguous repeated evidence, unmapped evidence, and table- or
figure-only evidence. Define the text-evidence and abstention subsets
according to the v4.1 plan.
"""

from typing import Any, Dict, List, Optional
import re
from pydantic import BaseModel, Field

OFFICIAL_QASPER_VERSION = "0.3.0"
OFFICIAL_QASPER_REVISION = "006d967a57a550974051a8f9a3ba0814bb653456"


class QasperAnnotation(BaseModel):
    answer: str
    evidence: List[str] = Field(default_factory=list)
    unanswerable: bool = False
    extractive_spans: List[str] = Field(default_factory=list)
    yes_no: Optional[bool] = None
    mapped_parent_ids: List[str] = Field(default_factory=list)
    mapping_status: str = "not_mapped"
    figure_table_evidence: List[str] = Field(default_factory=list)


class QasperSample(BaseModel):
    question_id: str
    paper_id: str
    question: str
    annotations: List[QasperAnnotation] = Field(default_factory=list)
    reference_sets: List[List[str]] = Field(default_factory=list)
    unmapped_evidence: List[str] = Field(default_factory=list)


def normalize_evidence_text(text: str) -> str:
    """Normalize text for consistent substring matching across PDF/HTML variants."""
    return re.sub(r"\s+", " ", text.strip().lower())


def map_evidence_to_paragraphs(
    sample: QasperSample,
    paragraphs: List[Dict[str, Any]],
) -> QasperSample:
    """Map gold evidence strings from annotations to unique parent paragraph IDs."""
    norm_paras = [
        (
            p.id if hasattr(p, "id") else p["id"],
            normalize_evidence_text(p.text if hasattr(p, "text") else p["text"]),
        )
        for p in paragraphs
    ]

    all_reference_sets: List[List[str]] = []
    unmapped: List[str] = []

    for ann in sample.annotations:
        if ann.unanswerable:
            continue

        ann_parent_ids, failures, text_count = [], [], 0
        ann.figure_table_evidence = []
        for ev_str in ann.evidence:
            if "FLOAT SELECTED" in ev_str:
                ann.figure_table_evidence.append(ev_str)
                continue
            norm_ev = normalize_evidence_text(ev_str)
            if not norm_ev:
                failures.append(ev_str)
                continue
            text_count += 1
            matches = [pid for pid,text in norm_paras if text and norm_ev in text]
            if len(matches)!=1:
                failures.append(ev_str)
            elif matches[0] not in ann_parent_ids:
                ann_parent_ids.append(matches[0])
        ann.mapped_parent_ids = ann_parent_ids
        ann.mapping_status = "fully_mapped" if text_count and not failures else "unmapped_or_ambiguous" if failures else "no_text_evidence"
        unmapped.extend(failures)
        if ann.mapping_status=="fully_mapped":
            all_reference_sets.append(ann_parent_ids)

    sample.reference_sets = all_reference_sets
    sample.unmapped_evidence = unmapped
    return sample


def classify_query_eligibility(sample: QasperSample) -> Dict[str, bool]:
    """Classify query into main text retrieval, abstention positive, and abstention negative populations."""
    has_annotations = len(sample.annotations) > 0
    all_unanswerable = has_annotations and all(a.unanswerable for a in sample.annotations)
    all_answerable = has_annotations and all(not a.unanswerable for a in sample.annotations)
    has_valid_text_ref = len(sample.reference_sets) > 0

    is_text_retrieval_eligible = any(
        (not a.unanswerable) for a in sample.annotations
    ) and has_valid_text_ref

    is_abstention_positive = all_answerable and has_valid_text_ref
    is_abstention_negative = all_unanswerable

    return {
        "is_text_retrieval_eligible": is_text_retrieval_eligible,
        "is_abstention_positive": is_abstention_positive,
        "is_abstention_negative": is_abstention_negative,
    }


def canonical_papers(raw):
    """Normalize official full_text/qas/nested answer records without losing annotations."""
    if isinstance(raw,list):
        if not all(isinstance(p,dict) and {'paper_id','paragraphs','questions'}<=p.keys() for p in raw):
            raise ValueError('Invalid canonical QASPER papers')
        ids=[];paper_ids=[]
        for paper in raw:
            paper_ids.append(paper['paper_id'])
            if not paper['paragraphs'] or len({p['id'] for p in paper['paragraphs']})!=len(paper['paragraphs']):
                raise ValueError('Missing text or duplicate canonical paragraph IDs')
            if any(not p.get('text','').strip() for p in paper['paragraphs']):
                raise ValueError('Empty canonical paragraph')
            for q in paper['questions']:
                ids.append(q['question_id'])
                if not q['question'].strip() or not q['annotations']:
                    raise ValueError('Missing canonical question/annotations')
                for annotation in q['annotations']:
                    ann=QasperAnnotation.model_validate(annotation)
                    if not ann.answer.strip(): raise ValueError('Missing canonical reference answer')
        if len(ids)!=len(set(ids)) or len(paper_ids)!=len(set(paper_ids)):
            raise ValueError('Duplicate canonical paper/question IDs')
        return raw
    if not isinstance(raw,dict) or not raw:
        raise ValueError('QASPER input must contain papers')
    papers=[]
    for paper_id,paper in raw.items():
        if not isinstance(paper,dict) or not {'full_text','qas'}<=paper.keys():
            raise ValueError('Expected official QASPER full_text/qas schema')
        paragraphs=[]
        if paper.get('abstract','').strip():
            paragraphs.append(dict(id='abstract',section_id='abstract',section_path='Abstract',text=paper['abstract'],order=0))
        for si,section in enumerate(paper['full_text']):
            for pi,text in enumerate(section['paragraphs']):
                if text.strip():
                    paragraphs.append(dict(id=f's{si}.p{pi}',section_id=f's{si}',section_path=section['section_name'] or 'Main',
                        text=text,order=len(paragraphs),locator=dict(dataset_name='qasper',paragraph_index=len(paragraphs))))
        if not paragraphs:
            raise ValueError('QASPER paper has no canonical text')
        questions=[]
        for qa in paper['qas']:
            annotations=[]
            for entry in qa['answers']:
                answer=entry['answer']
                unanswerable=answer.get('unanswerable',False)
                spans=answer.get('extractive_spans') or []
                yes_no=answer.get('yes_no')
                if unanswerable: text='Unanswerable'
                elif spans: text=', '.join(spans)
                elif answer.get('free_form_answer'): text=answer['free_form_answer']
                elif yes_no is not None: text='Yes' if yes_no else 'No'
                else: raise ValueError('QASPER annotation contains no answer')
                annotations.append(QasperAnnotation(answer=text,evidence=answer.get('evidence') or [],
                    unanswerable=unanswerable,extractive_spans=spans,yes_no=yes_no).model_dump())
            if not qa['question_id'] or not qa['question'].strip() or not annotations:
                raise ValueError('Missing question ID/text/annotations')
            questions.append(dict(question_id=qa['question_id'],question=qa['question'],annotations=annotations))
        papers.append(dict(paper_id=paper_id,title=paper.get('title',paper_id),paragraphs=paragraphs,questions=questions))
    ids=[q['question_id'] for p in papers for q in p['questions']]
    if len(ids)!=len(set(ids)):
        raise ValueError('Duplicate QASPER question IDs')
    return papers


def read_qasper(path, split, manifest=None):
    import json,hashlib,tarfile
    from pathlib import Path
    path=Path(path)
    content=path.read_bytes()
    checksum=hashlib.sha256(content).hexdigest()
    if manifest:
        expected=manifest.get('papers_sha256',manifest.get('sha256'))
        if manifest.get('split')!=split or expected!=checksum or manifest.get('version')!=OFFICIAL_QASPER_VERSION:
            raise ValueError('Dataset split/version/checksum mismatch')
    if tarfile.is_tarfile(path):
        with tarfile.open(path) as archive:
            matches=[m for m in archive.getmembers() if m.isfile() and m.name.endswith('.json') and f'-{split}-' in m.name]
            if len(matches)!=1:
                raise ValueError('Archive does not contain exactly one requested split')
            raw=json.loads(archive.extractfile(matches[0]).read())
    else:
        raw=json.loads(content)
        if isinstance(raw,dict) and set(raw)<={'train','dev','test'}:
            if split not in raw: raise ValueError('Missing requested split')
            raw=raw[split]
        for other in {'train','dev','test'}-{split}:
            if f'-{other}-' in path.name:
                raise ValueError('Requested split differs from dataset filename')
    return canonical_papers(raw), checksum


def select_questions(papers, limit=None, seed=42, question_ids=None, excluded_papers=()):
    import random,copy
    if limit is not None and limit<1: raise ValueError('Question limit must be positive')
    if question_ids is not None and len(question_ids)!=len(set(question_ids)):
        raise ValueError('Duplicate frozen question IDs')
    eligible=[(p,q) for p in papers if p['paper_id'] not in set(excluded_papers) for q in p['questions']
              if question_ids is None or q['question_id'] in set(question_ids)]
    if question_ids is not None and {q['question_id'] for _,q in eligible}!=set(question_ids):
        raise ValueError('Subset contains missing/excluded questions')
    random.Random(seed).shuffle(eligible)
    selected={q['question_id'] for _,q in eligible[:limit]}
    result=[]
    for p in papers:
        questions=[q for q in p['questions'] if q['question_id'] in selected]
        if questions:
            row=copy.deepcopy(p);row['questions']=questions;result.append(row)
    return result
