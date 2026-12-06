"""Compute retrieval metrics for scientific paper evaluation.

Calculate Recall@k, Paragraph Evidence F1@k, Candidate Recall@20, and
MRR@10 over valid reference sets according to the v4.1 QASPER protocol.
"""

from typing import Dict, List, Optional, Set

# Reference file checked during implementation; runtime scoring is local and independent.
QASPER_SCORER_SHA256 = "781aba7cd8e524bef4f0a1b4bf3504e5b02cb1d8d5bf32a8f0a89dfa83e86bfe"


def deduplicate_parent_predictions(
    predicted_chunk_ids: List[str],
    top_k: int = 5,
) -> List[str]:
    """Map candidate chunks to their parent paragraph IDs, deduplicating in rank order."""
    unique_parents: List[str] = []
    seen: Set[str] = set()

    for chunk_id in predicted_chunk_ids:
        parent_id = chunk_id.split(":")[0]
        if parent_id not in seen:
            seen.add(parent_id)
            unique_parents.append(parent_id)
            if len(unique_parents) >= top_k:
                break

    return unique_parents


def compute_retrieval_metrics(
    predicted_parents: List[str],
    valid_reference_sets: List[List[str]],
    k: int = 5,
    candidate_predictions: Optional[List[str]] = None,
) -> Dict[str, float]:
    """Compute per-query Recall@k, Paragraph Evidence F1@k, Candidate Recall@20, and MRR@10 maximized over valid reference sets."""
    if not valid_reference_sets:
        return {
            f"recall@{k}": 0.0,
            f"f1@{k}": 0.0,
            "candidate_recall@20": 0.0,
            "mrr@10": 0.0,
        }

    preds_at_k = predicted_parents[:k]
    preds_set = set(preds_at_k)

    # Candidate pool for Candidate Recall@20
    cand_preds = candidate_predictions if candidate_predictions is not None else predicted_parents
    cand_parents = deduplicate_parent_predictions(cand_preds, top_k=20)
    cand_set = set(cand_parents)

    max_recall = 0.0
    max_f1 = 0.0
    max_mrr = 0.0
    max_cand_recall = 0.0

    for ref_set in valid_reference_sets:
        gold_set = set(ref_set)
        if not gold_set:
            continue

        intersection = preds_set.intersection(gold_set)
        num_matched = len(intersection)

        recall = num_matched / len(gold_set)
        precision = num_matched / len(preds_set) if preds_set else 0.0

        if precision + recall > 0.0:
            f1 = (2.0 * precision * recall) / (precision + recall)
        else:
            f1 = 0.0

        cand_recall = len(cand_set.intersection(gold_set)) / len(gold_set)
        if cand_recall > max_cand_recall:
            max_cand_recall = cand_recall

        # MRR@10: check first relevant hit in top 10
        mrr = 0.0
        for rank_idx, pred in enumerate(predicted_parents[:10], start=1):
            if pred in gold_set:
                mrr = 1.0 / rank_idx
                break

        if recall > max_recall:
            max_recall = recall
        if f1 > max_f1:
            max_f1 = f1
        if mrr > max_mrr:
            max_mrr = mrr

    return {
        f"recall@{k}": max_recall,
        f"f1@{k}": max_f1,
        "candidate_recall@20": max_cand_recall,
        "mrr@10": max_mrr,
    }


def answer_f1(prediction, references):
    """QASPER official-compatible token F1, max over annotation answers.

    Independent implementation of the SQuAD normalization used by AllenAI:
    https://github.com/allenai/qasper-led-baseline/blob/main/scripts/evaluator.py
    Empty token intersections score zero, including two empty strings.
    """
    import re,string
    from collections import Counter
    def tokens(text):
        text=''.join(c for c in text.lower() if c not in string.punctuation)
        return re.sub(r'\b(a|an|the)\b',' ',text).split()
    pred=tokens(prediction)
    scores=[]
    for reference in references:
        gold=tokens(reference)
        common=sum((Counter(pred)&Counter(gold)).values())
        scores.append(2*common/(len(pred)+len(gold)) if common else 0.0)
    return max(scores,default=0.0)


def paper_bootstrap(left, right, resamples=2000, seed=42):
    """Paired right-minus-left difference, resampling papers, never questions."""
    import random
    l={r['question_id']:r for r in left};r={x['question_id']:x for x in right}
    if set(l)!=set(r) or not l:
        raise ValueError('Paired comparison requires the same nonempty question IDs')
    groups={}
    for q,item in l.items():
        if item['paper_id']!=r[q]['paper_id']: raise ValueError('Paper pairing mismatch')
        groups.setdefault(item['paper_id'],[]).append(r[q]['answer_f1']-item['answer_f1'])
    keys=sorted(groups);rng=random.Random(seed);estimates=[]
    for _ in range(resamples):
        values=[v for _ in keys for v in groups[rng.choice(keys)]]
        estimates.append(sum(values)/len(values))
    estimates.sort()
    lower=estimates[int(.025*(len(estimates)-1))];upper=estimates[int(.975*(len(estimates)-1))]
    return dict(delta=sum(r[q]['answer_f1']-l[q]['answer_f1'] for q in l)/len(l),
        ci95=[lower,upper],resamples=resamples,cluster='paper',quality_regression=upper<0)


def summarize_answering(rows, mode):
    import statistics
    success=[r for r in rows if r['status'] not in {'failed','cancelled','refused'} and not r.get('technical_stop') and not r.get('retrieval_degraded')]
    score=lambda items: sum(r['answer_f1'] for r in items)/len(items) if items else None
    activated=[r for r in rows if r.get('answering_metadata',{}).get('recovery_rounds',0)]
    abstained=[r for r in success if r.get('answering_metadata',{}).get('answer_outcome')=='abstained']
    negatives=[r for r in rows if r.get('all_unanswerable')]
    positives=[r for r in rows if r.get('all_answerable')]
    latency=sorted(r['wall_seconds'] for r in rows)
    return dict(total_questions=len(rows),successful_questions=len(success),answer_f1_itt=score(rows),
        answer_f1_success_only=score(success),
        technical_stop_rate=sum(bool(r.get('technical_stop')) for r in rows)/len(rows) if rows else None,
        retrieval_degradation_rate=sum(bool(r.get('retrieval_degraded')) for r in rows)/len(rows) if rows else None,
        technical_failure_rate=(len(rows)-len(success))/len(rows) if rows else None,
        answer_coverage=sum(r.get('answering_metadata',{}).get('answer_outcome') in {'answered','partial'} for r in success)/len(rows) if rows else None,
        correct_abstention_rate=sum(r in abstained for r in negatives)/len(negatives) if negatives else None,
        false_abstention_rate=sum(r in abstained for r in positives)/len(positives) if positives else None,
        recovery_activation_rate=len(activated)/len(rows) if rows else None,
        recovery_answer_f1={kind:sum(r.get('recovery_comparison')==kind for r in activated) for kind in ['improved','unchanged','worsened']},
        recovery_human_support_completeness='not_evaluated',human_grounding='not_evaluated',human_completeness='not_evaluated',
        live_qa_latency={'p50':statistics.median(latency),'p95':latency[int(.95*(len(latency)-1))]} if mode=='live' and latency else 'not_evaluated',
        answer_f1_by_type={kind:score([r for r in rows if r.get('best_reference_type')==kind]) for kind in ['extractive','abstractive','boolean','none']},
        provenance_id_validity=statistics.mean([r['citation_id_validity'] for r in rows if r.get('citation_id_validity') is not None]) if any(r.get('citation_id_validity') is not None for r in rows) else None,
        provenance_quote_span_validity=statistics.mean([r['quote_span_validity'] for r in rows if r.get('quote_span_validity') is not None]) if any(r.get('quote_span_validity') is not None for r in rows) else None,
        internal_verifier_claim_counts={v:sum((r.get('internal_verdicts') or {}).get(v,0) for r in rows) for v in ['supported','contradicted','not_enough_evidence']},
        internal_verifier_support_precision=(sum((r.get('internal_verdicts') or {}).get('supported',0) for r in rows)/sum(sum((r.get('internal_verdicts') or {}).values()) for r in rows)) if any(r.get('internal_verdicts') and sum(r['internal_verdicts'].values()) for r in rows) else None,
        execution_timing_mode=mode,input_tokens=sum(r['input_tokens'] for r in rows),output_tokens=sum(r['output_tokens'] for r in rows),
        physical_calls=sum(r['physical_calls'] for r in rows),usage_estimated=any(r['usage_estimated'] for r in rows))


def compare_answering_runs(left_dir, right_dir, resamples=2000):
    import json
    from pathlib import Path
    def read(directory):
        directory=Path(directory)
        return json.loads((directory/'manifest.json').read_text()),[json.loads(line) for line in (directory/'results.jsonl').read_text().splitlines()]
    lm,left=read(left_dir);rm,right=read(right_dir)
    for key in ('config_hash','dataset_sha256','subset_sha256','split','gateway','retrieval_endpoint','embedding_endpoint','rerank_endpoint','prompt_version','schema_version'):
        if lm[key]!=rm[key]: raise ValueError('Incomparable runs: '+key)
    for row in left+right:
        summary=row['answering_metadata']
        if summary['recovery_rounds']>1 or summary['correction_count']>1 or summary['retrieval_rounds']>2 or row['physical_calls']>4:
            raise ValueError('Hard answering budget/counter violation')
        limits=rm['effective_config']['limits']
        if row['input_tokens']>limits['max_input_tokens'] or row['output_tokens']>limits['max_output_tokens']:
            raise ValueError('Hard token budget violation')
    ld={r['question_id']:r for r in left};rd={r['question_id']:r for r in right}
    if set(ld)!=set(rd): raise ValueError('Paired runs have different question IDs')
    mismatches=[q for q in ld if lm['method_id']!='B0' and rm['method_id']!='B0' and ld[q]['initial_view_hash']!=rd[q]['initial_view_hash']]
    live=lm['mode']==rm['mode']=='live' and not mismatches
    return dict(paired_questions=len(ld),initial_evidence_mismatches=mismatches,
        answer_f1_comparison=paper_bootstrap(left,right,resamples) if live else 'not_evaluated',
        quality_regression=paper_bootstrap(left,right,resamples)['quality_regression'] if live else 'not_evaluated',
        human_grounding_comparison='not_evaluated',live_latency_comparison='not_evaluated' if not live else dict(
            left=[r['wall_seconds'] for r in left],right=[r['wall_seconds'] for r in right]))
