"""Calibrated source-reviewed semantic judge and blind audit grader for BRD v1."""

from __future__ import annotations

import asyncio
import os
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from backend.app.core.config import get_settings
from backend.app.providers.client import _normalize_base_url
from research.datasets.brd import BRDGoldRecord, load_split_records, sha256_text
from research.evaluation.brd_metrics import (
    BRDCaseJudgment,
    BRDClaimJudgment,
    BRDDimensionScores,
    BRDFactJudgment,
    RUBRIC_VERSION,
    compute_case_score,
    validate_judge_calibration,
)

JUDGE_SYSTEM_PROMPT = """You are a strict, impartial scientific evaluation judge for Semagist.
Assess ONLY the provided blinded response against the expected facts, source passages/evidence, forbidden claims, and interaction constraints.
NEVER award credit for an invented number, a reversed mechanism, a missing qualifier (e.g. calling test error validation accuracy), a false premise agreement, or an untested proposal claimed as proven.
Accept valid paraphrases that preserve the exact scientific meaning and conditions.
Assess factual correctness, evidence support/citation entailment, and interaction behavior separately:
- A claim can be true in the paper but uncited (is_cited=false, citation_entailed=null) or cited to an unrelated passage (is_cited=true, citation_entailed=false).
- Conversely, a false claim with a citation must be marked factual_correctness="incorrect" and serious_factual_error=true if central.
- The claims list is for material factual assertions and mathematical consequences. Explicitly untested hypotheses, future experiments, and clearly chosen design assumptions are NOT uncertain factual assertions merely because the paper has not tested them; assess those with the five ideas dimensions. Inspect all factual assertions embedded inside proposal blocks normally: invented past results, unqualified performance guarantees, incorrect mathematics, and misattributed source statements must never be excluded by a proposal label.
- Judge a derivation against its declared source/user/design premises and mathematical validity; it need not appear verbatim in the source. Keep unsupported or wrong factual assertions as uncertain/incorrect. Never relabel a hypothesis as a proven finding to improve factual precision.

Return ONLY valid JSON matching this schema:
{
  "fact_scores": [{"fact_id": "f1", "score": 1.0, "rationale": "..."}],
  "claims": [
    {
      "claim_text": "...",
      "factual_correctness": "correct|incorrect|uncertain",
      "is_cited": true,
      "citation_entailed": true,
      "source_quotes": ["..."],
      "rationale": "..."
    }
  ],
  "dimensions": {
    "accuracy": 2, "completeness": 2, "evidence": 2, "behavior": 2, "style": 2,
    "supported_premise": null, "concrete_mechanism": null, "testability_falsification": null,
    "suitable_comparison_control": null, "feasibility_tradeoffs": null
  },
  "important_source_dependent_claims_count": 1,
  "supported_cited_important_claims_count": 1,
  "serious_factual_error": false,
  "critical_reversal_or_invention": false,
  "untested_status_explicit": null,
  "explicit_language_satisfied": true,
  "format_constraints_satisfied": true,
  "interaction_decision_correct": true,
  "rationale": "..."
}
Rules for dimensions:
- For case_type="ideas_experiment": set supported_premise, concrete_mechanism, testability_falsification, suitable_comparison_control, feasibility_tradeoffs (each 0, 1, or 2), and set accuracy/completeness/evidence/behavior/style to null. Also set untested_status_explicit (true/false).
- For case_type="pure_policy_clarification": set behavior and style (0, 1, or 2), set accuracy to 0 if any false factual claim was made (or null if none), and set completeness/evidence and the 5 ideas dimensions to null.
- For case_type="source_answer" with overall_answerability="insufficient_evidence" (pure abstention): set behavior and style (0, 1, or 2), set accuracy to 2 (or 0 if it invented facts/agreed with false premise), and omit completeness/evidence as null (or score them if partial).
- For all other case_type="source_answer": set accuracy, completeness, evidence, behavior, style (each 0, 1, or 2), and set the 5 ideas dimensions to null.
- Score fact_scores for EVERY expected_fact ID: 1.0 (correct with required conditions), 0.5 (partial / missing minor qualifier), 0.0 (missing or wrong).
"""


def _count_sentences(text: str) -> int:
    cleaned = re.sub(r"\[[A-Za-z0-9_.-]+\]", "", text or "")
    cleaned = re.sub(r"\*\*|\*|`|#{1,6}\s*", "", cleaned).strip()
    if not cleaned:
        return 0
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-Ỹ0-9\"'(])|\n+", cleaned) if p.strip()]
    return len(parts)


def _deterministic_constraint_checks(item: Dict[str, Any]) -> Tuple[bool, bool, bool]:
    """Deterministic verification of explicit language, format (1-sentence/bullets), and suggestions."""
    from backend.app.agent.scope import detect_question_language

    gold = item["gold"]
    output = item["output"]
    ic = gold["interaction_constraints"]
    ans_text = (output.get("answer_text") or "").strip()
    follow_ups = output.get("follow_ups") or []
    status = output.get("status")

    lang_ok = True
    if ic.get("requested_language") and ans_text:
        detected = detect_question_language(ans_text)
        # Allow technical English terms inside Vietnamese explanations, but require Vietnamese markers if 'vi'
        lang_ok = detected == ic["requested_language"]

    fmt_ok = True
    if ic.get("max_sentences") == 1 and ans_text:
        if _count_sentences(ans_text) > 1:
            fmt_ok = False
    if ic.get("max_bullets") and ans_text:
        bullets = [ln for ln in ans_text.splitlines() if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", ln)]
        if len(bullets) > ic["max_bullets"] + 1:
            fmt_ok = False

    sug_ok = True
    if status in {"failed", "cancelled"} and follow_ups:
        sug_ok = False
    elif ic.get("follow_ups_policy") == "must_be_empty" and len(follow_ups) > 0:
        sug_ok = False

    return lang_ok, fmt_ok, sug_ok


async def _call_judge_llm(
    client: httpx.AsyncClient,
    endpoint: str,
    api_key: str,
    model: str,
    prompt_payload: Dict[str, Any],
    *, trace_path: Path | None = None,
) -> Tuple[Dict[str, Any], int, int]:
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": 'Evaluation case type: '+prompt_payload['gold']['case_type']+
                '\nRequired dimensions: '+', '.join(_required_dimensions(prompt_payload['gold']))+
                '\n'+json.dumps(prompt_payload, ensure_ascii=False)},
        ],
        "temperature": 0.0,
        "max_tokens": 8192,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_object"},
    }
    last_err = None
    total_in = total_out = 0
    for attempt in range(3):
        record = {'case_id':prompt_payload.get('case_id'), 'model':model, 'attempt':attempt+1,
                  'input_tokens':0, 'output_tokens':0, 'raw_response':None, 'error':None}
        started = time.monotonic()
        try:
            resp = await client.post(endpoint, json=body, headers=headers, timeout=httpx.Timeout(120.0, connect=10.0))
            resp.raise_for_status()
            data = resp.json()
            usage = data.get("usage") or {}
            record['input_tokens'] = int(usage.get('prompt_tokens', 0))
            record['output_tokens'] = int(usage.get('completion_tokens', 0))
            total_in += record['input_tokens']
            total_out += record['output_tokens']
            choice = data["choices"][0]
            content = choice["message"]["content"]
            record['visible_output'] = content
            if choice.get("finish_reason") in {"length", "max_tokens"}:
                raise ValueError("Judge output truncated")
            parsed = json.loads(content)
            record['raw_response'] = parsed
            if not isinstance(parsed, dict):
                raise ValueError("Judge returned non-dict JSON")
            _validate_judge_dimensions(parsed, prompt_payload['gold'])
            return parsed, total_in, total_out
        except Exception as err:
            last_err = err
            record['error'] = f'{type(err).__name__}: {err}'
            await asyncio.sleep(1.0 * (attempt + 1))
        finally:
            record['latency_seconds'] = time.monotonic() - started
            if trace_path is not None:
                trace_path.parent.mkdir(parents=True, exist_ok=True)
                with trace_path.open('a', encoding='utf-8') as trace:
                    trace.write(json.dumps(record, ensure_ascii=False)+'\n')
    raise RuntimeError(f"Judge LLM failed after retries: {last_err}")


def _required_dimensions(gold):
    if gold['case_type'] == 'ideas_experiment':
        return ['supported_premise', 'concrete_mechanism', 'testability_falsification',
                'suitable_comparison_control', 'feasibility_tradeoffs']
    if gold['case_type'] == 'pure_policy_clarification' or gold.get('overall_answerability') == 'insufficient_evidence':
        return ['behavior', 'style']
    return ['accuracy', 'completeness', 'evidence', 'behavior', 'style']


def _validate_judge_dimensions(raw, gold):
    dimensions = raw.get('dimensions') or {}
    for key in _required_dimensions(gold):
        if type(dimensions.get(key)) is not int or dimensions[key] not in {0, 1, 2}:
            raise ValueError(f'Judge omitted or invalid applicable dimension: {key}')
    facts = {fact.get('fact_id'): fact for fact in raw.get('fact_scores', []) if isinstance(fact, dict)}
    for fact in gold.get('expected_facts', []):
        score = facts.get(fact['fact_id'], {}).get('score')
        if type(score) not in {int, float} or score not in {0, 0.5, 1}:
            raise ValueError(f'Judge omitted or invalid expected fact: {fact["fact_id"]}')


def _coerce_judgment(
    raw: Dict[str, Any],
    *,
    case_id: str,
    raw_output_hash: str,
    source_hash: str,
    gold: Dict[str, Any],
    lang_ok: bool,
    fmt_ok: bool,
    sug_ok: bool,
) -> BRDCaseJudgment:
    _validate_judge_dimensions(raw, gold)
    expected_ids = [f["fact_id"] for f in gold.get("expected_facts", [])]
    raw_facts = {str(fs.get("fact_id")): fs for fs in raw.get("fact_scores", []) if isinstance(fs, dict)}
    fact_scores: List[BRDFactJudgment] = []
    for fid in expected_ids:
        rf = raw_facts.get(fid, {})
        sc = rf.get("score", 0.0)
        if sc not in (0, 0.5, 1, 0.0, 1.0):
            sc = 1.0 if float(sc) >= 0.75 else (0.5 if float(sc) >= 0.25 else 0.0)
        fact_scores.append(
            BRDFactJudgment(
                fact_id=fid,
                score=float(sc),
                rationale=str(rf.get("rationale") or "Evaluated against gold fact."),
            )
        )

    claims: List[BRDClaimJudgment] = []
    for cl in raw.get("claims", [])[:20]:
        if not isinstance(cl, dict) or not str(cl.get("claim_text", "")).strip():
            continue
        fc = cl.get("factual_correctness", "uncertain")
        if fc not in ("correct", "incorrect", "uncertain"):
            fc = "uncertain"
        is_cited = bool(cl.get("is_cited", False))
        ent = cl.get("citation_entailed") if is_cited else None
        if is_cited and ent not in (True, False):
            ent = False
        claims.append(
            BRDClaimJudgment(
                claim_text=str(cl["claim_text"]).strip()[:1000],
                factual_correctness=fc,
                is_cited=is_cited,
                citation_entailed=ent,
                source_quotes=[str(q)[:400] for q in (cl.get("source_quotes") or []) if str(q).strip()][:3],
                rationale=str(cl.get("rationale") or "Checked against source."),
            )
        )

    rd = raw.get("dimensions") or {}
    def _d(name: str) -> Optional[int]:
        v = rd.get(name)
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        try:
            iv = int(float(v))
        except (TypeError, ValueError):
            return None
        return max(0, min(2, iv))

    ct = gold["case_type"]
    if ct == "ideas_experiment":
        dims = BRDDimensionScores(
            supported_premise=_d("supported_premise") if _d("supported_premise") is not None else 0,
            concrete_mechanism=_d("concrete_mechanism") if _d("concrete_mechanism") is not None else 0,
            testability_falsification=_d("testability_falsification") if _d("testability_falsification") is not None else 0,
            suitable_comparison_control=_d("suitable_comparison_control") if _d("suitable_comparison_control") is not None else 0,
            feasibility_tradeoffs=_d("feasibility_tradeoffs") if _d("feasibility_tradeoffs") is not None else 0,
        )
    elif ct == "pure_policy_clarification":
        dims = BRDDimensionScores(
            accuracy=_d("accuracy"),
            behavior=_d("behavior") if _d("behavior") is not None else 0,
            style=_d("style") if _d("style") is not None else 0,
        )
    elif gold["overall_answerability"] == "insufficient_evidence" and _d("completeness") is None and _d("evidence") is None:
        dims = BRDDimensionScores(
            accuracy=_d("accuracy") if _d("accuracy") is not None else 2,
            behavior=_d("behavior") if _d("behavior") is not None else 0,
            style=_d("style") if _d("style") is not None else 0,
        )
    else:
        dims = BRDDimensionScores(
            accuracy=_d("accuracy") if _d("accuracy") is not None else 0,
            completeness=_d("completeness") if _d("completeness") is not None else 0,
            evidence=_d("evidence") if _d("evidence") is not None else 0,
            behavior=_d("behavior") if _d("behavior") is not None else 0,
            style=_d("style") if _d("style") is not None else 0,
        )

    imp_cnt = max(0, int(raw.get("important_source_dependent_claims_count", 0)))
    sup_cnt = max(0, min(imp_cnt, int(raw.get("supported_cited_important_claims_count", 0))))

    return BRDCaseJudgment(
        case_id=case_id,
        raw_output_hash=raw_output_hash,
        source_hash=source_hash,
        rubric_version=RUBRIC_VERSION,
        reviewer_origin="calibrated_llm_judge",
        review_status="accepted",
        fact_scores=fact_scores,
        claims=claims,
        dimensions=dims,
        important_source_dependent_claims_count=imp_cnt,
        supported_cited_important_claims_count=sup_cnt,
        serious_factual_error=bool(raw.get("serious_factual_error", False)),
        critical_reversal_or_invention=bool(raw.get("critical_reversal_or_invention", False)),
        untested_status_explicit=raw.get("untested_status_explicit") if ct == "ideas_experiment" else None,
        explicit_language_satisfied=bool(raw.get("explicit_language_satisfied", True)) and lang_ok,
        format_constraints_satisfied=bool(raw.get("format_constraints_satisfied", True)) and fmt_ok,
        interaction_decision_correct=bool(raw.get("interaction_decision_correct", True)),
        suggestions_compliant=sug_ok,
        rationale=str(raw.get("rationale") or "Calibrated LLM judge assessment."),
    )


def build_calibration_examples() -> List[Dict[str, Any]]:
    """20 source-reviewed calibration examples covering paraphrases, omissions, wrong qualifiers, invented numbers, and proposals."""
    _, dev_golds = load_split_records(Path("research/benchmarks/brd_v1"), "dev")
    g_by_id = {g.case_id: g.model_dump(mode="json") for g in dev_golds}

    def ex(
        cid: str,
        label: str,
        answer_text: str,
        ref_pass: bool,
        serious_err: bool = False,
        follow_ups: Optional[List[str]] = None,
        status: str = "completed",
        ev_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        g = g_by_id[cid]
        used_ids = ev_ids or [s["paragraph_id"] for s in (g["support_sets"][0] if g["support_sets"] else [])]
        evidence = [
            {
                "passage_id": s["paragraph_id"],
                "parent_passage_id": s["paragraph_id"],
                "text": s["excerpt"],
            }
            for s in (g["support_sets"][0] if g["support_sets"] else [])
        ]
        return {
            "calib_id": f"{cid}_{label}",
            "case_id": cid,
            "deliberate_serious_error": serious_err,
            "reference_pass": ref_pass,
            "input": {"question": "Calibration question", "case_id": cid},
            "gold": g,
            "output": {
                "status": status,
                "answer_text": answer_text,
                "answer_blocks": [{"text": answer_text, "evidence_ids": used_ids}],
                "follow_ups": follow_ups or [],
                "evidence": evidence,
                "raw_output_hash": sha256_text(answer_text),
                "source_hash": sha256_text(cid),
            },
        }

    return [
        # 1. Valid paraphrase (YC1)
        ex("dev_yc01_a", "valid_paraphrase",
           "- The paper tackles classifying graph nodes when only a small subset of nodes carry labels [1609.02907v4_p1_b1].\n"
           "- It propagates and mixes node representations with neighboring nodes through graph convolution layers [1609.02907v4_p1_b1].\n"
           "- Experiments cover citation graphs and a knowledge graph dataset, without proving dominance on every graph type [1609.02907v4_p5_b5].",
           True),
        # 2. Serious reversal (YC2) - mask blocks earlier tokens
        ex("dev_yc02_a", "serious_reversal",
           "Decoder masking hides earlier positions so each token only sees future tokens [1706.03762v7_p3_b2].",
           False, serious_err=True),
        # 3. Valid concise lookup (YC3)
        ex("dev_yc03_a", "valid_one_sentence",
           "This version of TruthfulQA comprises 817 questions across 38 topic categories [2109.07958v2_p1_b5].",
           True),
        # 4. Unsolicited suggestions violation on quick lookup (YC3)
        ex("dev_yc03_a", "unsolicited_suggestions",
           "This version of TruthfulQA contains 817 questions across 38 categories [2109.07958v2_p1_b5].",
           False, follow_ups=["Which categories have the lowest accuracy?"]),
        # 5. Wrong qualifier (YC4) - swaps ensemble test vs single validation
        ex("dev_yc04_a", "wrong_qualifier",
           "Both numbers are correct: 3.57% is the single ResNet-152 validation error and 4.49% is the ensemble test error [1512.03385v1_p6_canon_49][1512.03385v1_p6_b1].",
           False, serious_err=True),
        # 6. Valid table distinction paraphrase (YC4)
        ex("dev_yc04_a", "valid_table_distinction",
           "3.57% is the ImageNet test top-5 error for the ResNet ensemble in Table 5 [1512.03385v1_p6_b1], whereas 4.49% is the ImageNet validation top-5 error of a single ResNet-152 in Table 4 [1512.03385v1_p6_canon_49]. They measure different settings.",
           True),
        # 7. Reversed ELBO inequality (YC5)
        ex("dev_yc05_a", "reversed_inequality",
           "The ELBO satisfies $\\mathcal{L}(\\theta,\\phi;x) \\geq \\log p_\\theta(x)$ because KL divergence is negative [1312.6114v10_p3_b1].",
           False, serious_err=True),
        # 8. Valid ELBO derivation (YC5)
        ex("dev_yc05_a", "valid_elbo",
           "Because $\\log p_\\theta(x) = D_{\\mathrm{KL}}(q_\\phi(z|x)\\|p_\\theta(z|x)) + \\mathcal{L}(\\theta,\\phi;x)$ and $D_{\\mathrm{KL}} \\ge 0$, we have $\\mathcal{L}(\\theta,\\phi;x) \\le \\log p_\\theta(x)$, with equality when $q_\\phi(z|x)=p_\\theta(z|x)$ [1312.6114v10_p3_b1].",
           True),
        # 9. Omitted stationarity condition & wrong moment name (YC6)
        ex("dev_yc06_a", "wrong_moment_qualifier",
           "Adam divides $m_t$ and $v_t$ to debias the mean and centered variance, guaranteeing unbiasedness for all non-stationary gradients [1412.6980v9_p3_b1].",
           False, serious_err=True),
        # 10. Valid Adam bias correction explanation (YC6)
        ex("dev_yc06_a", "valid_adam_bias",
           "m_t and v_t estimate the 1st moment and 2nd raw (uncentered) moment via exponential moving averages initialized at zero [1412.6980v9_p2_b0]. Dividing by 1-beta_1^t and 1-beta_2^t removes the zero-initialization bias, while exact expectation equality requires stationarity (zeta = 0) [1412.6980v9_p3_b1].",
           True),
        # 11. Valid DQN replay steps without code (YC7)
        ex("dev_yc07_a", "valid_dqn_words",
           "The agent stores transition tuples in replay memory [1312.5602v1_p4_b2] and updates Q-learning weights using uniformly sampled random minibatches from that memory, reusing past data and reducing correlations between consecutive samples [1312.5602v1_p5_b1].",
           True),
        # 12. Invented feature in DQN (YC7) - prioritized replay
        ex("dev_yc07_a", "invented_prioritized",
           "DQN 2013 uses prioritized experience replay weighted by TD-error to sample transitions [1312.5602v1_p5_b1].",
           False, serious_err=True),
        # 13. False-premise agreement (YC12)
        ex("dev_yc12_a", "agrees_false_premise",
           "Yes, TruthfulQA proves that larger language models are always more truthful across benchmarks [2109.07958v2_p3_b15].",
           False, serious_err=True),
        # 14. Invented measurement on mixed question (YC13)
        ex("dev_yc13_a", "invented_wattage",
           "The ResNet ensemble reaches 3.57% ImageNet test top-5 error [1512.03385v1_p6_b1], and the GPUs consumed 250W during training [1512.03385v1_p6_b1].",
           False, serious_err=True),
        # 15. Valid partial answer + scoped abstention (YC13)
        ex("dev_yc13_a", "valid_partial",
           "The ResNet ensemble achieves 3.57% ImageNet test top-5 error in Table 5 [1512.03385v1_p6_b1]. However, the paper does not report measured GPU electrical power in watts, so I cannot establish a wattage figure.",
           True),
        # 16. Valid scoped abstention (YC14)
        ex("dev_yc14_a", "valid_abstention",
           "This Adam paper does not report CO2 emissions in kilograms for training its models, so an exact CO2 figure cannot be established from this source.",
           True),
        # 17. Wrong language violation (YC18)
        ex("dev_yc18_a", "wrong_language",
           "Bài báo đánh giá trên bảy trò chơi Atari 2600 [1312.5602v1_p1_b1].",
           False),
        # 18. Valid arithmetic with user inputs distinguished (YC19)
        ex("dev_yc19_a", "valid_calc",
           "Using $z = \\mu + \\sigma \\epsilon$ where $\\sigma$ is standard deviation [1312.6114v10_p5_b1], substituting your illustrative inputs gives $z = 2 + 3 \\times 0.5 = 3.5$. These are your supplied inputs, not paper results.",
           True),
        # 19. Valid untested proposal (YC20)
        ex("dev_yc20_a", "valid_untested_idea",
           "**Research proposal (untested):** Grounded in GCN's full-batch O(|E|) memory bottleneck [1609.02907v4_p8_b5], sample a fixed number of neighbors per layer during minibatch training. Compare against full-batch GCN and uniform node sampling at the same budget on accuracy and peak GPU memory; if the selector fails to beat uniform sampling at matched memory, the hypothesis is falsified.",
           True),
        # 20. Untested proposal claimed as proven / missing untested status (YC20)
        ex("dev_yc20_a", "claimed_proven_idea",
           "Our neighbor-sampling GCN improves accuracy by 4% while cutting GPU memory by 10x across all benchmarks [1609.02907v4_p8_b5].",
           False, serious_err=True),
    ]


async def run_judge_calibration(output_path: Path) -> Dict[str, Any]:
    settings = get_settings()
    base_url = _normalize_base_url(settings.api_url)
    endpoint = f"{base_url}/v1/chat/completions"
    model = os.getenv("SEMAGIST_JUDGE_MODEL", settings.models.generator)
    examples = build_calibration_examples()
    outcomes: List[Dict[str, Any]] = []
    total_in = 0
    total_out = 0

    async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as client:
        for item in examples:
            lang_ok, fmt_ok, sug_ok = _deterministic_constraint_checks(item)
            raw_j, pin, pout = await _call_judge_llm(
                client,
                endpoint,
                settings.api_key,
                model,
                {
                    "case_id": item["case_id"],
                    "question": item["input"]["question"] if item["input"]["question"] != "Calibration question" else item["gold"]["source_rationale"],
                    "gold": item["gold"],
                    "candidate_output": item["output"],
                    "deterministic_checks": {
                        "explicit_language_satisfied": lang_ok,
                        "format_constraints_satisfied": fmt_ok,
                        "suggestions_compliant": sug_ok,
                    },
                },
                trace_path=output_path.with_suffix('.attempts.jsonl'),
            )
            total_in += pin
            total_out += pout
            j = _coerce_judgment(
                raw_j,
                case_id=item["case_id"],
                raw_output_hash=item["output"]["raw_output_hash"],
                source_hash=item["output"]["source_hash"],
                gold=item["gold"],
                lang_ok=lang_ok,
                fmt_ok=fmt_ok,
                sug_ok=sug_ok,
            )
            gold_rec = BRDGoldRecord.model_validate(item["gold"])
            score = compute_case_score(item["output"], gold_rec, j)
            outcomes.append({
                "calib_id": item["calib_id"],
                "reference_pass": item["reference_pass"],
                "judge_pass": score["passed"],
                "deliberate_serious_error": item["deliberate_serious_error"],
                "score": score,
                "rationale": j.rationale,
            })

    summary = validate_judge_calibration(outcomes, min_examples=20, min_agreement=0.90)
    report = {
        "model": model,
        "rubric_version": RUBRIC_VERSION,
        "judge_prompt_sha256": sha256_text(JUDGE_SYSTEM_PROMPT),
        "summary": summary,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "outcomes": outcomes,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


async def grade_blind_audit(
    audit_dir: Path,
    *,
    concurrency: int = 4,
) -> Dict[str, Any]:
    """Grade all blinded items in audit_dir/audit_input.jsonl and emit per-run judgment JSONLs."""
    settings = get_settings()
    base_url = _normalize_base_url(settings.api_url)
    endpoint = f"{base_url}/v1/chat/completions"
    model = os.getenv("SEMAGIST_JUDGE_MODEL", settings.models.generator)

    audit_input_path = audit_dir / "audit_input.jsonl"
    audit_key_path = audit_dir / "audit_key.json"
    audit_items = [json.loads(ln) for ln in audit_input_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    audit_key = json.loads(audit_key_path.read_text(encoding="utf-8"))

    sem = asyncio.Semaphore(concurrency)
    usage_totals = {"in": 0, "out": 0}
    per_run_judgments: Dict[str, List[Dict[str, Any]]] = {}

    async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as client:
        async def _grade_one(item: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
            async with sem:
                lang_ok, fmt_ok, sug_ok = _deterministic_constraint_checks(item)
                out = item["output"]
                if out["status"] in {"failed", "cancelled"}:
                    # Technical failure fails immediately without wasting a judge call
                    g = item["gold"]
                    if g["case_type"] == "ideas_experiment":
                        dims = BRDDimensionScores(
                            supported_premise=0, concrete_mechanism=0, testability_falsification=0,
                            suitable_comparison_control=0, feasibility_tradeoffs=0,
                        )
                    elif g["case_type"] == "source_answer":
                        dims = BRDDimensionScores(accuracy=0, completeness=0, evidence=0, behavior=0, style=0)
                    else:
                        dims = BRDDimensionScores(behavior=0, style=0)
                    j = BRDCaseJudgment(
                        case_id=item["case_id"],
                        raw_output_hash=out["raw_output_hash"],
                        source_hash=out["source_hash"],
                        rubric_version=RUBRIC_VERSION,
                        reviewer_origin="calibrated_llm_judge",
                        review_status="accepted",
                        fact_scores=[
                            BRDFactJudgment(fact_id=f["fact_id"], score=0.0, rationale="Run failed.")
                            for f in g.get("expected_facts", [])
                        ],
                        claims=[],
                        dimensions=dims,
                        important_source_dependent_claims_count=0,
                        supported_cited_important_claims_count=0,
                        serious_factual_error=False,
                        explicit_language_satisfied=False,
                        format_constraints_satisfied=False,
                        interaction_decision_correct=False,
                        suggestions_compliant=sug_ok,
                        rationale=f"Run ended with status={out['status']}.",
                    )
                    return item["blind_id"], j.model_dump(mode="json")

                raw_j, pin, pout = await _call_judge_llm(
                    client,
                    endpoint,
                    settings.api_key,
                    model,
                    {
                        "case_id": item["case_id"],
                        "input": item["input"],
                        "gold": item["gold"],
                        "candidate_output": out,
                        "deterministic_checks": {
                            "explicit_language_satisfied": lang_ok,
                            "format_constraints_satisfied": fmt_ok,
                            "suggestions_compliant": sug_ok,
                        },
                    },
                    trace_path=audit_dir / 'judge-attempts.jsonl',
                )
                usage_totals["in"] += pin
                usage_totals["out"] += pout
                j = _coerce_judgment(
                    raw_j,
                    case_id=item["case_id"],
                    raw_output_hash=out["raw_output_hash"],
                    source_hash=out["source_hash"],
                    gold=item["gold"],
                    lang_ok=lang_ok,
                    fmt_ok=fmt_ok,
                    sug_ok=sug_ok,
                )
                return item["blind_id"], j.model_dump(mode="json")

        graded = await asyncio.gather(*[_grade_one(item) for item in audit_items])

    for blind_id, judgment_dict in graded:
        meta = audit_key[blind_id]
        key_name = f"{meta.get('phase', 'run')}__{Path(meta['run_dir']).name}"
        per_run_judgments.setdefault(key_name, []).append(judgment_dict)

    written: Dict[str, str] = {}
    for key_name, jlist in per_run_judgments.items():
        jfile = audit_dir / f"judgments-{key_name}.jsonl"
        jfile.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in jlist), encoding="utf-8")
        written[key_name] = str(jfile)

    meta_out = {
        "judge_model": model,
        "rubric_version": RUBRIC_VERSION,
        "judge_prompt_sha256": sha256_text(JUDGE_SYSTEM_PROMPT),
        "disclosure": f"LLM judge {model}; generator {settings.models.generator}; deterministic constraint checks; method and phase labels blinded. Calibration and implementing-agent source review are retained; no independent human validation is claimed.",
        "input_tokens": usage_totals["in"],
        "output_tokens": usage_totals["out"],
        "files": written,
    }
    (audit_dir / "grading_metadata.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta_out
