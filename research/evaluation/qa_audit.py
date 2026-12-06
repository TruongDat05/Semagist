"""Summarize the quality of answers and their cited sources.

Apply the rubric for correctness, completeness, citation support,
coverage, and abstention on the frozen subset. Record citation validity
from ID checks.

Compare A1 and A2 on the same questions. Link observations to source
evidence, the model, and the run ID, and report successes, errors,
usage, and cost.
"""

from typing import Any, Dict, List


def run_qa_audit(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Ingest evaluation QA outputs and judgments to compute quality, citation, and abstention metrics."""
    total_queries = len(results)
    if total_queries == 0:
        return {
            "total_queries": 0,
            "citation_validity": None,
            "average_rubric_score": None,
            "unanswerable_abstention_accuracy": None,
            "false_abstention_count": 0,
            "rubric_distribution": {"0": 0, "1": 0, "2": 0},
            "citation_support_precision": None,
        }

    total_emitted_citations = 0
    valid_citations = 0

    rubric_scores: List[int] = []
    rubric_counts = {"0": 0, "1": 0, "2": 0}

    total_claims = 0
    supported_claims = 0

    unanswerable_total = 0
    justified_abstentions = 0
    false_abstentions = 0

    for item in results:
        is_unanswerable = item.get("is_unanswerable_gold", False)
        abstained = (item.get("abstained", False) or item.get("status") == "abstain") and item.get("status") not in {"failed","cancelled","refused"}

        # Abstention tracking
        if is_unanswerable:
            unanswerable_total += 1
            if abstained:
                justified_abstentions += 1
        else:
            if abstained:
                false_abstentions += 1

        # Citation validity
        emitted = item.get("emitted_citation_ids", [])
        available = set(item.get("available_evidence_ids", []))
        total_emitted_citations += len(emitted)
        for cid in emitted:
            if cid in available:
                valid_citations += 1

        # Rubric & claim support
        judgment = item.get("human_judgment", {})
        score = judgment.get("score")
        if score is not None and score in (0, 1, 2):
            rubric_scores.append(score)
            rubric_counts[str(score)] += 1

        total_claims += judgment.get("total_claims", 0)
        supported_claims += judgment.get("supported_claims", 0)

    citation_validity = (
        valid_citations / total_emitted_citations if total_emitted_citations > 0 else None
    )
    avg_rubric = (
        sum(rubric_scores) / len(rubric_scores) if rubric_scores else None
    )
    abstention_accuracy = (
        justified_abstentions / unanswerable_total if unanswerable_total > 0 else None
    )
    support_precision = (
        supported_claims / total_claims if total_claims > 0 else None
    )

    return {
        "total_queries": total_queries,
        "citation_validity": citation_validity,
        "valid_citations_count": valid_citations,
        "total_emitted_citations_count": total_emitted_citations,
        "average_rubric_score": avg_rubric,
        "rubric_distribution": rubric_counts,
        "unanswerable_total": unanswerable_total,
        "justified_abstentions": justified_abstentions,
        "unanswerable_abstention_accuracy": abstention_accuracy,
        "false_abstention_count": false_abstentions,
        "citation_support_precision": support_precision,
    }


def export_blind_audit(results, output_dir, seed=42):
    """No labels are fabricated. Keep the method mapping in a separate local file."""
    import random,json
    from pathlib import Path
    from backend.app.retrieval.context import digest
    rows=list(results);random.Random(seed).shuffle(rows)
    blind=[];key={}
    for row in rows:
        id='audit_'+digest([row['identity_hash'],row['question_id']])[:24]
        key[id]=dict(question_id=row['question_id'],method_id=row['method_id'],identity_hash=row['identity_hash'])
        blind.append(dict(audit_id=id,question=row['question'],answer_blocks=row['answer_blocks'],sources=row['evidence']))
    output_dir=Path(output_dir)
    (output_dir/'audit_input.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in blind))
    (output_dir/'audit_key.json').write_text(json.dumps(key,indent=2))
    (output_dir/'human_judgments.jsonl').touch(exist_ok=True)


def import_human_judgments(path, key_path):
    import json
    from pathlib import Path
    key=json.loads(Path(key_path).read_text());judgments={}
    for line in Path(path).read_text().splitlines():
        row=json.loads(line);id=row['audit_id']
        if id not in key or id in judgments: raise ValueError('Unknown/duplicate blind audit ID')
        if row.get('score') not in (0,1,2) or not row.get('source_quotes'):
            raise ValueError('Human judgment requires rubric score and source quotation rationale')
        if not 0<=row.get('supported_claims',-1)<=row.get('total_claims',-1):
            raise ValueError('Invalid human claim counts')
        judgments[id]={**key[id],**row}
    return judgments


def summarize_human_judgments(results, judgments):
    """Independent labels remain optional and separate from internal verifier output."""
    by_key={(r['identity_hash'],r['question_id'],r['method_id']):r for r in results}
    values=[]
    for judgment in judgments.values():
        key=(judgment['identity_hash'],judgment['question_id'],judgment['method_id'])
        if key not in by_key: raise ValueError('Human label does not bind this run/result')
        values.append(judgment)
    if not values: return dict(human_grounding='not_evaluated',human_completeness='not_evaluated')
    total=sum(v['total_claims'] for v in values)
    complete=[v['completeness'] for v in values if 'completeness' in v]
    if any(not 0<=v<=1 for v in complete): raise ValueError('Human completeness must be between zero and one')
    return dict(human_audited_answers=len(values),human_grounding=sum(v['supported_claims'] for v in values)/total if total else None,
        human_completeness=sum(complete)/len(complete) if complete else 'not_evaluated',
        human_average_rubric=sum(v['score'] for v in values)/len(values))
