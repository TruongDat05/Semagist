# Semagist evaluation

Recorded results for **Semagist v1.0** on [**ArxivResearchBench**](https://huggingface.co/datasets/TruongDat05/ArxivResearchBench). The release contains aggregate results, a 400-question paired score table, and paper figures. Evaluator model identities and internal experiment identifiers are omitted.

**Test:** 400 questions · 302 Provided Papers + 98 Literature Discovery · 200 Normal + 200 Deep Research.

**Validation reported here:** 48 Literature Discovery questions · 17 Normal + 31 Deep Research.

> Results include test-informed refinement. They describe recorded research configurations and do not establish performance on an untouched holdout or certify the current source checkout. See [methodology and selection history](METHODOLOGY.md).

## Benchmark comparison

![Recorded quality and pass rate: historical baselines under Protocol A and architecture ablations under Protocol B, each on 400 test questions.](figures/benchmark_progression.svg)

*Solid bars: quality. Hatched bars: pass rate. Protocols are separated because their grading procedures differ. All attempted questions, including failures, remain in headline averages.* [Paper PDF](figures/benchmark_progression.pdf) · [PNG](figures/benchmark_progression.png)

### Historical baselines — Protocol A

| Configuration | Quality ↑ | Pass rate ↑ | Major flags ↓ | Answer F1 ↑ | Numerical accuracy ↑ | Mean pipeline USD/query ↓ |
|---|---:|---:|---:|---:|---:|---:|
| B0 — Direct LLM | 32.47% | 8.75% | 80 / 400 | 0.2198 | 9.20% | $0.000748 |
| B1 — Sparse RAG (BM25) | 66.26% | 42.00% | 9 / 400 | 0.3584 | 36.69% | $0.001037 |
| B2 — Hybrid RAG + Rerank | 72.47% | 52.25% | 5 / 400 | 0.3732 | 39.55% | $0.001210 |
| Semagist v0 (Prototype) | 71.74% | 51.75% | 15 / 400 | 0.3139 | 41.54% | $0.001961 |
| Semagist v1.0-base (bridge) | 88.60% | 77.50% | 3 / 400 | 0.4080 | 58.08% | $0.006216 |

### Architecture ablations — Protocol B

| Configuration | Quality ↑ | Pass rate ↑ | Any / major flags ↓ | Failed ↓ | Numerical accuracy ↑ | Mean latency ↓ | Mean pipeline USD/query ↓ |
|---|---:|---:|---:|---:|---:|---:|---:|
| Semagist v1.0-base | 89.34% | 78.50% | 13 / 9 | 3 / 400 | 58.08% | 28.35 s | $0.006216 |
| Semagist v1.0-layout | 91.02% | 82.38% | 9 / 8 | 2 / 400 | 63.43% | 36.29 s | $0.006435 |
| Semagist v1.0-early | 91.27% | 83.25% | 11 / 8 | 4 / 400 | 62.69% | 34.85 s | $0.006377 |
| Semagist v1.0 (Release) | 91.70% | 84.75% | 6 / 5 | 4 / 400 | 63.06% | 28.38 s | $0.006165 |

All flag counts in this table use 400 questions. Quality is normalized rubric score, not exact-match accuracy. Protocol B averages the two blinded graders' quality and pass indicators and uses the union of hallucination flags. Costs are recorded online pipeline costs, excluding evaluation charges and indexing; missing usage may make them lower bounds.

The same frozen **v1.0-base** outputs score **88.60% / 77.50%** quality/pass under Protocol A and **89.34% / 78.50%** under Protocol B. Major flags change from **3 to 9**. This bridge preserves context; it does not make the protocols interchangeable. The nine leaderboard entries represent eight configurations and one additional grading record.

## Literature Discovery

![Literature Discovery test ablation: quality, pass rate, and any or major hallucination counts for four configurations on 98 questions.](figures/discovery_ablation.svg)

*Major flags are included in any flags; counts are not additive. Zero means zero observed flags on this subset.* [Paper PDF](figures/discovery_ablation.pdf) · [PNG](figures/discovery_ablation.png)

| Configuration | Quality ↑ | Pass rate ↑ | Any / major flags ↓ | Failed ↓ |
|---|---:|---:|---:|---:|
| Semagist v1.0-base | 82.35% | 61.73% | 5 / 2 | 1 / 98 |
| Semagist v1.0-layout | 82.58% | 63.78% | 1 / 1 | 1 / 98 |
| Semagist v1.0-early | 85.51% | 68.88% | 3 / 3 | 1 / 98 |
| Semagist v1.0 (Release) | 89.14% | 76.53% | 0 / 0 | 0 / 98 |

Relative to **v1.0-base**, the final configuration improves overall test quality by **2.36 pp** (reported paired `p = 0.0081`) and pass rate by **6.25 pp**. Any hallucination flags fall from **13 to 6**, and major flags from **9 to 5** across all 400 questions.

Relative to **v1.0-layout**, Discovery quality improves by **6.56 pp** (reported `p < 0.0001`) and pass rate by **12.76 pp**. Across all 400 questions, however, the quality difference is **+0.68 pp** (`p = 0.3453`), with **−1.23 pp** on Provided Papers. The recorded Discovery gain is not evidence of a statistically significant overall gain over layout.

## Validation comparison

![Literature Discovery validation: layout versus final v1.0 quality and pass rate on all 48 questions, 17 Normal questions, and 31 Deep Research questions.](figures/validation_comparison.svg)

*This is the reported 48-question validation check before the final test rerun. The three views share the same questions.* [Paper PDF](figures/validation_comparison.pdf) · [PNG](figures/validation_comparison.png)

Quality rises from **83.36% to 89.69%** (**+6.33 pp**, reported paired `p ≈ 0.00065`); pass rate rises from **59.38% to 71.88%**. Both configurations have zero observed hallucination flags on this validation subset. These are unadjusted p-values; source selection history and limitations are documented in [METHODOLOGY.md](METHODOLOGY.md).

## Failure accounting

The final 400-question run contains **354 completed, 42 partial, and 4 failed responses**. Failed rows score zero quality and pass; partial responses retain their recorded grades. All four failures are on Provided Papers / Deep Research. Discovery has **81 completed and 17 partial** responses, with no failures. Its zero hallucination flags do not mean every answer is complete or correct.

## Public artifacts

| Artifact | Contents |
|---|---|
| [Leaderboard JSON](results/leaderboard.json) / [CSV](results/leaderboard.csv) | Nine result records with neutral protocol labels; matching columns and values |
| [Paired test CSV](results/arxiv_research_bench/test_400/paired_4way_test.csv) | 400 question IDs, task/mode assignments, and four configurations' quality/pass scores |
| [Detailed test results](results/arxiv_research_bench/test_400/) | Baselines, protocol bridge, ablations, subgroup scores, and recorded costs |
| [Validation results](results/arxiv_research_bench/valid_48_discovery/discovery_validation.json) | Aggregate 48-question comparison and subgroup results |
| [Paper figure files and captions](figures/README.md) | Vector PDF/SVG, 400-DPI PNG, and LaTeX inclusion example |
| [Methodology](METHODOLOGY.md) | Metrics, protocol differences, failure policy, and interpretation limits |
| [Manifest](manifest.json) | Complete artifact inventory and SHA-256 checksums |

## Verify and rebuild

Verification uses the Python standard library. Figure rendering needs matplotlib and NumPy as listed in [`requirements.txt`](requirements.txt).

```bash
# Check checksums, all leaderboard columns, 400 paired rows, subgroup
# aggregates, figure input hashes, and public-file hygiene.
python3 evaluation/scripts/verify_results.py

# Rebuild PDF, SVG, and PNG figures from the released JSON results.
python3 evaluation/scripts/generate_figures.py
```

For intentional source or figure changes, run `python3 evaluation/scripts/verify_results.py --refresh-manifest` after rebuilding, then verify again without the flag. Rebuilding figures performs no model calls. This package checks consistency of saved results; it does not rerun the benchmark or independently validate the original grading.
