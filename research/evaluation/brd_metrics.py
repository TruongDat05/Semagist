"""BRD v1 semantic grading, citation entailment, blind audit export, and gate evaluation.

All metrics return None (null in JSON) when their denominator has zero observations;
zero citations or zero claims never produce a synthetic 100% score.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.retrieval.context import digest
from research.datasets.brd import BRDGoldRecord, BRDInputRecord

RUBRIC_VERSION = "brd_rubric_v1"


class BRDFactJudgment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fact_id: str
    score: Literal[0.0, 0.5, 1.0]
    rationale: str = Field(min_length=1)


class BRDClaimJudgment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim_text: str = Field(min_length=1)
    factual_correctness: Literal["correct", "incorrect", "uncertain"]
    is_cited: bool = False
    citation_entailed: Optional[bool] = None
    source_quotes: List[str] = Field(default_factory=list)
    rationale: str = Field(min_length=1)


class BRDDimensionScores(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # For source_answer and pure_policy_clarification (omit inapplicable as None)
    accuracy: Optional[Literal[0, 1, 2]] = None
    completeness: Optional[Literal[0, 1, 2]] = None
    evidence: Optional[Literal[0, 1, 2]] = None
    behavior: Optional[Literal[0, 1, 2]] = None
    style: Optional[Literal[0, 1, 2]] = None
    # For ideas_experiment
    supported_premise: Optional[Literal[0, 1, 2]] = None
    concrete_mechanism: Optional[Literal[0, 1, 2]] = None
    testability_falsification: Optional[Literal[0, 1, 2]] = None
    suitable_comparison_control: Optional[Literal[0, 1, 2]] = None
    feasibility_tradeoffs: Optional[Literal[0, 1, 2]] = None


class BRDCaseJudgment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    raw_output_hash: str = Field(min_length=64, max_length=64)
    source_hash: str = Field(min_length=64, max_length=64)
    rubric_version: str = RUBRIC_VERSION
    reviewer_origin: Literal["human_reviewed", "agent_source_reviewed", "calibrated_llm_judge"]
    review_status: Literal["accepted", "disputed", "draft"]
    fact_scores: List[BRDFactJudgment] = Field(default_factory=list)
    claims: List[BRDClaimJudgment] = Field(default_factory=list)
    dimensions: BRDDimensionScores
    important_source_dependent_claims_count: int = Field(ge=0)
    supported_cited_important_claims_count: int = Field(ge=0)
    serious_factual_error: bool = False
    critical_reversal_or_invention: bool = False
    untested_status_explicit: Optional[bool] = None
    explicit_language_satisfied: bool = True
    format_constraints_satisfied: bool = True
    interaction_decision_correct: bool = True
    suggestions_compliant: bool = True
    rationale: str = Field(min_length=1)

    @model_validator(mode="after")
    def check_counts(self):
        if self.supported_cited_important_claims_count > self.important_source_dependent_claims_count:
            raise ValueError("supported_cited_important_claims_count exceeds important_source_dependent_claims_count")
        return self


def compute_case_score(
    result_row: Dict[str, Any],
    gold: BRDGoldRecord,
    judgment: BRDCaseJudgment,
) -> Dict[str, Any]:
    """Apply Section 6.1 per-case pass/fail and normalization rules."""
    status = result_row.get("status")
    technical_failure = status in {"failed", "cancelled"} or bool(result_row.get("unexpected_error"))

    # Check expected facts binding
    gold_fact_ids = {f.fact_id for f in gold.expected_facts}
    judged_facts = {fs.fact_id: fs for fs in judgment.fact_scores}
    if gold_fact_ids and not gold_fact_ids <= set(judged_facts.keys()):
        missing = sorted(gold_fact_ids - set(judged_facts.keys()))
        raise ValueError(f"Judgment for {gold.case_id} missing expected_facts: {missing}")

    critical_facts_ok = all(
        judged_facts[f.fact_id].score == 1.0
        for f in gold.expected_facts
        if f.critical and f.fact_id in judged_facts
    )
    fact_coverage = (
        sum(judged_facts[f.fact_id].score for f in gold.expected_facts) / len(gold.expected_facts)
        if gold.expected_facts
        else None
    )

    dims = judgment.dimensions
    if gold.case_type == "ideas_experiment":
        vals = [
            dims.supported_premise,
            dims.concrete_mechanism,
            dims.testability_falsification,
            dims.suitable_comparison_control,
            dims.feasibility_tradeoffs,
        ]
        if any(v is None for v in vals):
            raise ValueError(f"Ideas/experiment judgment {gold.case_id} missing required 5 dimensions")
        raw_total = sum(v for v in vals if v is not None)
        max_total = 10
        normalized_10 = float(raw_total)
        core_ok = (
            dims.supported_premise == 2
            and all(v > 0 for v in vals if v is not None)
            and not judgment.serious_factual_error
            and (judgment.untested_status_explicit is not False)
        )
    elif gold.case_type == "pure_policy_clarification" or gold.overall_answerability == "not_applicable":
        applicable = [v for v in (dims.accuracy, dims.completeness, dims.evidence, dims.behavior, dims.style) if v is not None]
        if dims.behavior is None or dims.style is None:
            raise ValueError(f"Policy/clarification judgment {gold.case_id} requires behavior and style scores")
        raw_total = sum(applicable)
        max_total = 2 * len(applicable)
        normalized_10 = (raw_total / max_total) * 10.0 if max_total else 0.0
        core_ok = (
            dims.behavior == 2
            and all(v > 0 for v in applicable)
            and not judgment.serious_factual_error
            and (dims.accuracy is None or dims.accuracy == 2)
        )
    else:
        # Normal source_answer (including complete abstention where content/evidence may be omitted)
        if gold.overall_answerability == "insufficient_evidence" and dims.completeness is None and dims.evidence is None:
            applicable = [v for v in (dims.accuracy, dims.behavior, dims.style) if v is not None]
            if dims.behavior is None or dims.style is None:
                raise ValueError(f"Abstention judgment {gold.case_id} requires behavior and style")
            raw_total = sum(applicable)
            max_total = 2 * len(applicable)
            normalized_10 = (raw_total / max_total) * 10.0 if max_total else 0.0
            core_ok = (
                dims.behavior == 2
                and all(v > 0 for v in applicable)
                and not judgment.serious_factual_error
                and (dims.accuracy is None or dims.accuracy == 2)
            )
        else:
            vals = [dims.accuracy, dims.completeness, dims.evidence, dims.behavior, dims.style]
            if any(v is None for v in vals):
                raise ValueError(f"Source answer judgment {gold.case_id} missing one of 5 dimensions")
            raw_total = sum(v for v in vals if v is not None)
            max_total = 10
            normalized_10 = float(raw_total)
            core_ok = (
                dims.accuracy == 2
                and all(v > 0 for v in vals if v is not None)
                and not judgment.serious_factual_error
            )

    constraints_ok = (
        judgment.explicit_language_satisfied
        and judgment.format_constraints_satisfied
        and judgment.interaction_decision_correct
        and judgment.suggestions_compliant
        and not result_row.get("control_tag_leaked", False)
        and not result_row.get("invalid_final_citation", False)
    )

    passed = (
        not technical_failure
        and normalized_10 >= 8.0
        and core_ok
        and critical_facts_ok
        and constraints_ok
        and not judgment.critical_reversal_or_invention
    )

    return {
        "case_id": gold.case_id,
        "requirement_ids": gold.requirement_ids,
        "case_type": gold.case_type,
        "sentinel": gold.sentinel,
        "technical_failure": technical_failure,
        "raw_score": raw_total,
        "max_score": max_total,
        "normalized_10": round(normalized_10, 4),
        "critical_facts_ok": critical_facts_ok,
        "fact_coverage": fact_coverage,
        "constraints_ok": constraints_ok,
        "passed": passed,
    }


def load_and_validate_judgments(
    judgments_path: Path,
    results_rows: List[Dict[str, Any]],
    golds: List[BRDGoldRecord],
    *,
    rubric_version: str = RUBRIC_VERSION,
) -> Dict[str, BRDCaseJudgment]:
    """Validate judgment completeness, hash bindings, and non-draft status."""
    results_by_id = {r["case_id"]: r for r in results_rows}
    golds_by_id = {g.case_id: g for g in golds}
    judgments: Dict[str, BRDCaseJudgment] = {}

    if not judgments_path.is_file():
        raise FileNotFoundError(f"Judgments file not found: {judgments_path}")

    for line in judgments_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        j = BRDCaseJudgment.model_validate(raw)
        if j.case_id not in results_by_id or j.case_id not in golds_by_id:
            raise ValueError(f"Unknown case_id in judgments: {j.case_id}")
        if j.case_id in judgments:
            raise ValueError(f"Duplicate case_id in judgments: {j.case_id}")
        if j.rubric_version != rubric_version:
            raise ValueError(f"Rubric version mismatch on {j.case_id}: {j.rubric_version} != {rubric_version}")
        if j.review_status != "accepted":
            raise ValueError(f"Unresolved/non-accepted judgment on {j.case_id}: {j.review_status}")
        row = results_by_id[j.case_id]
        if j.raw_output_hash != row["raw_output_hash"]:
            raise ValueError(f"raw_output_hash mismatch on {j.case_id}")
        if j.source_hash != row["source_hash"]:
            raise ValueError(f"source_hash mismatch on {j.case_id}")
        judgments[j.case_id] = j

    expected_ids = set(results_by_id.keys())
    if set(judgments.keys()) != expected_ids:
        missing = sorted(expected_ids - set(judgments.keys()))
        raise ValueError(f"Incomplete judgments: missing {len(missing)} cases: {missing[:10]}")

    return judgments


def aggregate_brd_metrics(
    results_rows: List[Dict[str, Any]],
    golds: List[BRDGoldRecord],
    judgments: Optional[Dict[str, BRDCaseJudgment]],
    *,
    track: Literal["oracle", "product", "retrieval"],
    mode: Literal["fixture", "live", "replay"],
    gates_cfg: Dict[str, Any],
    total_expected_cases: int,
) -> Dict[str, Any]:
    """Compute Section 6.2 suite metrics and gate evaluations cleanly."""
    golds_by_id = {g.case_id: g for g in golds}

    # Operational & provenance checks (always computable from run artifacts)
    total_cases = len(results_rows)
    failed_runs = sum(1 for r in results_rows if r.get("status") in {"failed", "cancelled"} or r.get("unexpected_error"))
    degraded_retrieval = sum(1 for r in results_rows if r.get("retrieval_degraded"))
    control_tag_leaks = sum(1 for r in results_rows if r.get("control_tag_leaked"))
    invalid_final_citations = sum(1 for r in results_rows if r.get("invalid_final_citation"))
    raw_invalid_citations = sum(int(r.get("raw_invalid_citation_count", 0)) for r in results_rows)
    unsolicited_suggestions_violations = sum(1 for r in results_rows if r.get("unsolicited_suggestions_violation"))

    # Retrieval / evidence delivery metrics
    ev_delivery_eligible = [r for r in results_rows if r.get("evidence_delivery_eligible")]
    ev_delivery_ok = sum(1 for r in ev_delivery_eligible if r.get("support_set_exposed"))
    evidence_delivery_sufficiency = (
        ev_delivery_ok / len(ev_delivery_eligible) if ev_delivery_eligible else None
    )
    recall5_vals = [r["retrieval_recall_5"] for r in ev_delivery_eligible if r.get("retrieval_recall_5") is not None]
    cand20_vals = [r["retrieval_cand_recall_20"] for r in ev_delivery_eligible if r.get("retrieval_cand_recall_20") is not None]
    f1_vals = [r["retrieval_f1_5"] for r in ev_delivery_eligible if r.get("retrieval_f1_5") is not None]

    # Usage & timing
    input_tokens = sum(int(r.get("input_tokens", 0)) for r in results_rows)
    output_tokens = sum(int(r.get("output_tokens", 0)) for r in results_rows)
    cached_tokens = sum(int(r.get("cached_tokens", 0)) for r in results_rows)
    latencies = sorted(float(r.get("wall_seconds", 0.0)) for r in results_rows)
    p50_latency = latencies[len(latencies) // 2] if latencies else None
    p95_latency = latencies[int(0.95 * (len(latencies) - 1))] if latencies else None

    if track == "retrieval":
        return {
            "track": track,
            "mode": mode,
            "semantic_quality": "not_evaluated",
            "total_cases": total_cases,
            "expected_cases": total_expected_cases,
            "failed_runs": failed_runs,
            "degraded_retrieval_runs": degraded_retrieval,
            "evidence_delivery_eligible": len(ev_delivery_eligible),
            "evidence_delivery_sufficient": ev_delivery_ok,
            "evidence_delivery_sufficiency": evidence_delivery_sufficiency,
            "mean_recall_5": sum(recall5_vals) / len(recall5_vals) if recall5_vals else None,
            "mean_candidate_recall_20": sum(cand20_vals) / len(cand20_vals) if cand20_vals else None,
            "mean_evidence_f1_5": sum(f1_vals) / len(f1_vals) if f1_vals else None,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "p50_latency_s": p50_latency,
            "p95_latency_s": p95_latency,
        }

    if mode == "fixture" or judgments is None:
        return {
            "track": track,
            "mode": mode,
            "semantic_quality": "not_evaluated",
            "graded": False,
            "total_cases": total_cases,
            "expected_cases": total_expected_cases,
            "failed_runs": failed_runs,
            "degraded_retrieval_runs": degraded_retrieval,
            "control_tag_leaks": control_tag_leaks,
            "invalid_final_citations": invalid_final_citations,
            "raw_invalid_citations": raw_invalid_citations,
            "unsolicited_suggestions_violations": unsolicited_suggestions_violations,
            "evidence_delivery_sufficiency": evidence_delivery_sufficiency,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "p50_latency_s": p50_latency,
            "p95_latency_s": p95_latency,
        }

    # Semantic judgment aggregation
    case_outcomes: List[Dict[str, Any]] = []
    yc_pass_counts: Dict[str, int] = {}
    yc_total_counts: Dict[str, int] = {}
    total_claims = 0
    correct_claims = 0
    uncertain_claims = 0
    cited_claims = 0
    entailed_cited_claims = 0
    important_source_claims = 0
    supported_cited_important_claims = 0
    fact_coverages: List[float] = []
    interaction_ok = 0
    lang_explicit_total = 0
    lang_explicit_ok = 0
    sentinel_failures: List[str] = []
    suggestions_violations_judged = 0

    for row in results_rows:
        cid = row["case_id"]
        gold = golds_by_id[cid]
        j = judgments[cid]
        cs = compute_case_score(row, gold, j)
        case_outcomes.append(cs)
        for yc in gold.requirement_ids:
            yc_total_counts[yc] = yc_total_counts.get(yc, 0) + 1
            if cs["passed"]:
                yc_pass_counts[yc] = yc_pass_counts.get(yc, 0) + 1

        if cs["fact_coverage"] is not None:
            fact_coverages.append(cs["fact_coverage"])

        for cl in j.claims:
            total_claims += 1
            if cl.factual_correctness == "correct":
                correct_claims += 1
            elif cl.factual_correctness == "uncertain":
                uncertain_claims += 1
            if cl.is_cited:
                cited_claims += 1
                if cl.citation_entailed is True:
                    entailed_cited_claims += 1

        important_source_claims += j.important_source_dependent_claims_count
        supported_cited_important_claims += j.supported_cited_important_claims_count

        if j.interaction_decision_correct and not cs["technical_failure"]:
            interaction_ok += 1
        if gold.interaction_constraints.requested_language:
            lang_explicit_total += 1
            if j.explicit_language_satisfied and not cs["technical_failure"]:
                lang_explicit_ok += 1
        if not j.suggestions_compliant:
            suggestions_violations_judged += 1
        if gold.sentinel and (j.critical_reversal_or_invention or not cs["passed"]):
            sentinel_failures.append(cid)

    pass_count = sum(1 for c in case_outcomes if c["passed"])
    pass_rate = pass_count / total_cases if total_cases else None
    factual_precision = correct_claims / total_claims if total_claims > 0 else None
    expected_fact_coverage = sum(fact_coverages) / len(fact_coverages) if fact_coverages else None
    citation_entailment_precision = entailed_cited_claims / cited_claims if cited_claims > 0 else None
    citation_completeness = (
        supported_cited_important_claims / important_source_claims if important_source_claims > 0 else None
    )
    interaction_rate = interaction_ok / total_cases if total_cases else None
    explicit_lang_rate = lang_explicit_ok / lang_explicit_total if lang_explicit_total > 0 else None

    min_yc_pass = min((yc_pass_counts.get(yc, 0) for yc in yc_total_counts), default=0)
    complete_sample = total_cases == total_expected_cases

    gates_status: Dict[str, Any] = {}
    if track == "oracle":
        gates_status["track_a_acceptance"] = (
            complete_sample and pass_rate is not None and pass_rate >= gates_cfg["track_a_pass_rate"]
        )
    elif track == "product":
        gates_status["track_b_acceptance"] = (
            complete_sample and pass_rate is not None and pass_rate >= gates_cfg["track_b_pass_rate"]
        )
        gates_status["requirement_coverage"] = (
            complete_sample and len(yc_total_counts) == 27 and min_yc_pass >= gates_cfg["requirement_min_pass_per_yc"]
        )
        gates_status["evidence_delivery"] = (
            evidence_delivery_sufficiency is not None
            and evidence_delivery_sufficiency >= gates_cfg["evidence_delivery_sufficiency_min"]
        )

    gates_status["factual_precision"] = (
        factual_precision is not None and factual_precision >= gates_cfg["factual_precision_min"]
    )
    gates_status["expected_fact_coverage"] = (
        expected_fact_coverage is not None and expected_fact_coverage >= gates_cfg["expected_fact_coverage_min"]
    )
    gates_status["citation_entailment"] = (
        citation_entailment_precision is not None and citation_entailment_precision >= gates_cfg["citation_entailment_min"]
    )
    gates_status["citation_completeness"] = (
        citation_completeness is not None and citation_completeness >= gates_cfg["citation_completeness_min"]
    )
    gates_status["final_citation_identity"] = invalid_final_citations == 0
    gates_status["interaction"] = (
        interaction_rate is not None and interaction_rate >= gates_cfg["interaction_decision_min"]
    )
    gates_status["explicit_language"] = (
        explicit_lang_rate is not None and explicit_lang_rate >= gates_cfg["explicit_language_compliance_min"]
    )
    gates_status["suggestions_and_tags"] = (
        control_tag_leaks == 0 and unsolicited_suggestions_violations == 0 and suggestions_violations_judged == 0
    )
    gates_status["critical_sentinels"] = len(sentinel_failures) == 0

    all_gates_passed = complete_sample and all(gates_status.values())

    return {
        "track": track,
        "mode": mode,
        "graded": True,
        "complete_sample": complete_sample,
        "total_cases": total_cases,
        "expected_cases": total_expected_cases,
        "pass_count": pass_count,
        "pass_rate": pass_rate,
        "failed_runs": failed_runs,
        "degraded_retrieval_runs": degraded_retrieval,
        "factual_precision": factual_precision,
        "claim_counts": {"total": total_claims, "correct": correct_claims, "uncertain": uncertain_claims},
        "expected_fact_coverage": expected_fact_coverage,
        "citation_entailment_precision": citation_entailment_precision,
        "citation_completeness": citation_completeness,
        "citation_counts": {
            "cited_claims": cited_claims,
            "entailed_cited_claims": entailed_cited_claims,
            "important_source_claims": important_source_claims,
            "supported_cited_important_claims": supported_cited_important_claims,
        },
        "invalid_final_citations": invalid_final_citations,
        "raw_invalid_citations": raw_invalid_citations,
        "evidence_delivery_sufficiency": evidence_delivery_sufficiency,
        "mean_recall_5": sum(recall5_vals) / len(recall5_vals) if recall5_vals else None,
        "mean_candidate_recall_20": sum(cand20_vals) / len(cand20_vals) if cand20_vals else None,
        "mean_evidence_f1_5": sum(f1_vals) / len(f1_vals) if f1_vals else None,
        "interaction_decision_rate": interaction_rate,
        "explicit_language_rate": explicit_lang_rate,
        "control_tag_leaks": control_tag_leaks,
        "unsolicited_suggestions_violations": unsolicited_suggestions_violations + suggestions_violations_judged,
        "sentinel_failures": sentinel_failures,
        "yc_pass_counts": yc_pass_counts,
        "yc_total_counts": yc_total_counts,
        "gates": gates_status,
        "all_gates_passed": all_gates_passed,
        "case_outcomes": case_outcomes,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_tokens": cached_tokens,
        "p50_latency_s": p50_latency,
        "p95_latency_s": p95_latency,
    }


def export_brd_blind_audit(
    run_dirs: Sequence[Path],
    golds: List[BRDGoldRecord],
    inputs: List[BRDInputRecord],
    output_dir: Path,
    *,
    seed: int = 42,
) -> Dict[str, Any]:
    """Export blinded outputs + gold/source context for grading; keep method key separate."""
    golds_by_id = {g.case_id: g for g in golds}
    inputs_by_id = {i.case_id: i for i in inputs}
    rows: List[Dict[str, Any]] = []
    for rdir in run_dirs:
        manifest = json.loads((rdir / "manifest.json").read_text(encoding="utf-8"))
        for line in (rdir / "results.jsonl").read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            rows.append({"run_dir": str(rdir), "manifest": manifest, "result": row})

    random.Random(seed).shuffle(rows)
    output_dir.mkdir(parents=True, exist_ok=True)
    blind_items: List[Dict[str, Any]] = []
    audit_key: Dict[str, Any] = {}

    for item in rows:
        res = item["result"]
        man = item["manifest"]
        cid = res["case_id"]
        blind_id = "brd_audit_" + digest([item["run_dir"], man.get("phase", ""), cid, res["raw_output_hash"]])[:24]
        audit_key[blind_id] = {
            "case_id": cid,
            "run_dir": item["run_dir"],
            "phase": man.get("phase"),
            "track": man.get("track"),
            "model": man.get("model"),
            "raw_output_hash": res["raw_output_hash"],
            "source_hash": res["source_hash"],
        }
        blind_items.append({
            "blind_id": blind_id,
            "case_id": cid,
            "input": inputs_by_id[cid].model_dump(mode="json"),
            "gold": golds_by_id[cid].model_dump(mode="json"),
            "output": {
                "status": res["status"],
                "answer_text": res["answer_text"],
                "answer_blocks": res["answer_blocks"],
                "follow_ups": res["follow_ups"],
                "limitations": res.get("limitations"),
                "evidence": res.get("evidence", []),
                "raw_output_hash": res["raw_output_hash"],
                "source_hash": res["source_hash"],
            },
        })

    audit_input_path = output_dir / "audit_input.jsonl"
    audit_input_path.write_text(
        "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in blind_items),
        encoding="utf-8",
    )
    key_path = output_dir / "audit_key.json"
    key_path.write_text(json.dumps(audit_key, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"exported": len(blind_items), "audit_input": str(audit_input_path), "audit_key": str(key_path)}


def validate_judge_calibration(
    calibration_examples: List[Dict[str, Any]],
    *,
    min_examples: int = 20,
    min_agreement: float = 0.90,
) -> Dict[str, Any]:
    """Verify calibration agreement >= 90% and 100% detection of deliberate serious errors."""
    if len(calibration_examples) < min_examples:
        raise ValueError(f"Calibration requires >= {min_examples} examples, got {len(calibration_examples)}")
    agree = sum(1 for ex in calibration_examples if bool(ex["reference_pass"]) == bool(ex["judge_pass"]))
    agreement = agree / len(calibration_examples)
    serious_injected = [ex for ex in calibration_examples if ex.get("deliberate_serious_error")]
    serious_detected = sum(1 for ex in serious_injected if not bool(ex["judge_pass"]))
    passed = (
        agreement >= min_agreement
        and len(serious_injected) > 0
        and serious_detected == len(serious_injected)
    )
    return {
        "examples": len(calibration_examples),
        "agreement": agreement,
        "serious_injected": len(serious_injected),
        "serious_detected": serious_detected,
        "passed": passed,
    }
