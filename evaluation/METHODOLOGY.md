# Evaluation methodology

This is a release of **recorded benchmark results**. Aggregate metrics and the 400-row paired test table are public. Evaluator model identities, provider routing, and internal experiment identifiers are omitted. The package supports checking reported numbers and rebuilding figures; it does not reproduce answer generation or grading from scratch.

## Dataset and execution modes

[ArxivResearchBench](https://huggingface.co/datasets/TruongDat05/ArxivResearchBench) separates **Provided Papers** (reasoning over supplied papers) from **Literature Discovery** (finding papers in a frozen metadata corpus, then reading selected full text).

| Reported subset | Normal | Deep Research | Total |
|---|---:|---:|---:|
| Test: Provided Papers | 157 | 145 | 302 |
| Test: Literature Discovery | 43 | 55 | 98 |
| **Test: all tasks** | **200** | **200** | **400** |
| Validation: Literature Discovery | 17 | 31 | 48 |

Normal and Deep Research are pipeline execution modes. They are separate from the dataset's General/Complex question taxonomy. Test mode assignments are reported as deterministic and stratified (`seed = 42`) and are preserved in the paired CSV. The 48-question validation subset is not the entire validation split.

## Configurations

| Public name | Configuration |
|---|---|
| B0 | Direct language-model answers without retrieval |
| B1 | Sparse retrieval with BM25 |
| B2 | Hybrid sparse/dense retrieval, reciprocal rank fusion, and reranking |
| Semagist v0 | Pre-release single-loop agentic retrieval prototype |
| v1.0-base | Meta-harness with adaptive decision control and claim auditing |
| v1.0-layout | Layout-preserving PDF table extraction and section-focused evidence selection |
| v1.0-early | Early full-text reading for Literature Discovery with a 20,000-character Normal budget |
| Semagist v1.0 | Layout-preserving extraction and balanced early full-text reading; 36,000-character Normal budget |

The source artifacts describe a fixed underlying model stack across these runs, with the additional decision controller in the v1.0 family. The results apply to those recorded configurations. The current source checkout and deployed services are not certified by this results package to match those configurations.

## Scoring groups and bridge

The same structured claim-level rubric was used in two grading groups. Neutral protocol labels preserve comparability boundaries without publishing evaluator identities.

| Protocol | Scope | Aggregation |
|---|---|---|
| **A** | B0, B1, B2, Semagist v0, and the v1.0-base bridge | One blinded grader |
| **B** | v1.0-base, v1.0-layout, v1.0-early, Semagist v1.0; validation comparison | Two blinded graders |

For Protocol B, quality averages the two normalized rubric scores and pass rate averages the two binary pass indicators. Thus, an individual question can contribute `0`, `0.5`, or `1` to pass rate. It is not the fraction passing both graders. Hallucination flags use the union: a question is flagged if either grader flags it. Major hallucinations are a subset of all flagged hallucinations.

The same 400 frozen **v1.0-base** outputs were scored in both protocols:

| Metric | Protocol A | Protocol B | Difference |
|---|---:|---:|---:|
| Quality | 88.60% | 89.34% | +0.74 pp |
| Pass rate | 77.50% | 78.50% | +1.00 pp |
| Major hallucinations | 3 / 400 | 9 / 400 | +6 flags |

The bridge is one configuration with two score records, not two independent systems. It does **not** establish equivalence between protocols: in particular, hallucination aggregation differs. Comparisons and significance claims should stay within a protocol. There is no Protocol A score for the final v1.0 configuration in this package.

The recorded rubric SHA-256 is `7255d44d961e5ada3cfa34845b287ede769718cf6227bb2d12de24c32f64b674`; evidence policy is `all_admitted_and_gold_v2`. The rubric contents, raw grading responses, and generation receipts are not included, so the hash identifies a recorded rubric without independently verifying its implementation here.

## Metrics and failure accounting

- **Quality:** mean recorded rubric score normalized to `[0, 1]`, displayed as a percentage. This is not exact-match accuracy.
- **Pass rate:** mean recorded rubric pass indicator; Protocol B uses the two-grader average described above.
- **Hallucinations:** count of questions flagged for any or major unsupported content, using the protocol's aggregation. Zero observed flags on a subset is not a population error guarantee.
- **Answer F1:** lexical answer overlap, retained as a diagnostic rather than the headline measure of scientific correctness.
- **Numerical / metadata accuracy:** deterministic checks supplied by the source evaluation. These have eligibility rules; the package does not supply the item-level eligibility masks needed to rederive their denominators.
- **Recall@5:** passage-level retrieval metric; paper Recall@5 is a separate field. Missing or inapplicable metrics remain `null` in JSON and blank in CSV.
- **Mean latency:** recorded end-to-end time per question in seconds, not time to first token or a production capacity measurement.
- **Mean pipeline cost:** recorded online pipeline expenditure per question in USD. Evaluation charges and indexing costs are separate fields in detailed artifacts and are excluded from this mean. Unrecorded usage can make reported costs lower bounds; these are historical observations, not current pricing or user charges.

All 400 attempted test questions remain in headline averages. In the final v1.0 run, **354 completed, 42 were partial, and 4 failed**. All four failed rows have zero quality and pass scores and belong to Provided Papers / Deep Research. Partial responses retain their recorded scores. Literature Discovery has 81 completed and 17 partial responses, with no failed responses. A zero failed count therefore does not mean every answer was complete or correct.

## Paired comparisons and interpretation

The source reports two-sided paired sign-flip permutation tests on per-question quality differences for matching `(sample_id, regime)` pairs: exact enumeration for at most 18 nonzero differences, otherwise 100,000 Monte Carlo draws. Original reported p-values are preserved. The package does not include the original random seeds for those draws or paired validation scores; exact reproduction of all reported p-values is therefore outside this release. The verifier recomputes test means, deltas, and win/tie/loss counts from the paired CSV.

| Comparison | Subset | Quality difference | Reported p-value |
|---|---|---:|---:|
| v1.0 vs base | Test, all 400 | +2.36 pp | 0.0081 |
| v1.0 vs layout | Test, all 400 | +0.68 pp | 0.3453 |
| v1.0 vs layout | Test, Provided Papers, 302 | −1.23 pp | 0.1111 |
| v1.0 vs layout | Test, Literature Discovery, 98 | +6.56 pp | < 0.0001 |
| v1.0 vs layout | Validation, Literature Discovery, 48 | +6.33 pp | 0.00065 |

These are unadjusted p-values across multiple comparisons. The overall gain versus layout is not statistically significant at the conventional 0.05 threshold. The discovery subset improves while Provided Papers quality is lower in the recorded rerun. Changes in provider outcomes and failures can affect those comparisons; the table alone does not isolate an architectural cause.

**Selection history:** the balanced early-reading configuration was developed after inspecting failures from an earlier test run, then passed the reported 48-question validation check before the final test rerun. The test results therefore include test-informed refinement and should not be presented as an untouched final holdout. A separate dataset split does not by itself establish paper-family independence or absence of earlier exposure. Fresh, frozen evaluation on unseen paper families is needed for a confirmatory generalization claim.

The detailed ablation JSON also preserves composite-analysis entries from the source. They are diagnostic combinations, not additional observed end-to-end systems, and are excluded from headline tables and figures. Failure-filtered scores are likewise excluded from the headline presentation.

## Figure conventions

Figures are generated from the released JSON data with matplotlib. All bar axes start at zero; exact displayed values are printed on the bars. Okabe–Ito blue and vermilion distinguish configurations, and hatching provides an additional visual cue. Every figure is 6.75 inches wide, with embedded TrueType fonts in vector PDF, outlined text in SVG, and 400-DPI PNG previews. No confidence intervals are invented from aggregate-only data.

See [figure files, captions, and LaTeX examples](figures/README.md). `figures/provenance.json` records the hashes of the plotting inputs. `manifest.json` records the release file inventory and checksums. Verification establishes internal consistency of the supplied artifacts, not the validity of the original live evaluation.
