<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="branding/semagist-lockup-dark.svg">
    <img src="branding/semagist-lockup.svg" alt="Semagist" width="300">
  </picture>
</p>

# Semagist

**Read scientific papers with evidence in view.**

Semagist brings paper discovery, reading, notes, and source-linked research answers into one workspace. It includes a web app, a FastAPI backend, and an optional Chrome extension for arXiv HTML papers.

[Get started](docs/setup.md) · [How it works](docs/architecture.md) · [Usage](docs/usage.md) · [Evaluation](evaluation/README.md) · [Dataset ↗](https://huggingface.co/datasets/TruongDat05/ArxivResearchBench)

## Research with the source at hand

- **Discover and compare papers.** Find relevant work and synthesize evidence across papers.
- **Read text, equations, tables, and figures.** Select evidence for detailed scientific questions.
- **Choose Normal or Deep Research.** Match the reading and search workflow to the question.
- **Inspect cited evidence.** Follow source links from an answer back to supporting passages.
- **Keep notes beside the paper.** Save reading notes, highlights, and annotations in the workspace.

## Benchmark results

The recorded **Semagist v1.0 research configuration** reaches **91.70% quality** and **84.75% pass rate** on the 400-question test split of [**ArxivResearchBench**](https://huggingface.co/datasets/TruongDat05/ArxivResearchBench), with all failed responses retained in the averages.

![ArxivResearchBench test results: baseline comparison under Protocol A and four-way Semagist ablation under Protocol B. Solid bars show quality and hatched bars show pass rate.](evaluation/figures/benchmark_progression.svg)

*The panels use different grading protocols. The base configuration appears in both as a bridge; the protocols are not interchangeable.* [Paper PDF](evaluation/figures/benchmark_progression.pdf)

| Test subset | Questions | Quality ↑ | Pass rate ↑ | Major flags ↓ | Failed ↓ |
|---|---:|---:|---:|---:|---:|
| All test questions | 400 | 91.70% | 84.75% | 5 | 4 |
| Provided Papers | 302 | 92.53% | 87.42% | 5 | 4 |
| Literature Discovery | 98 | 89.14% | 76.53% | 0 | 0 |

Quality is a normalized rubric score, not exact-match accuracy. The v1.0 results average two blinded graders' quality and pass indicators; hallucination flags use their union. Across all 400 questions, the run records **6 any / 5 major hallucination flags**, **42 partial responses**, **28.38 s** mean latency, and **$0.006165** recorded mean online pipeline cost per question, excluding evaluation charges and indexing. Missing usage may make costs lower bounds.

### Literature Discovery

![Literature Discovery test ablation on 98 questions: quality and pass rate, alongside any and major hallucination flag counts.](evaluation/figures/discovery_ablation.svg)

On 98 Discovery questions, final v1.0 improves quality from **82.35% to 89.14%** versus v1.0-base, with **zero observed hallucination flags**. A separate 48-question Discovery validation check records **89.69% quality** and **71.88% pass rate**. Zero flags describe these observed subsets and do not guarantee error-free answers.

The overall test gain over v1.0-base is **+2.36 percentage points** (reported paired `p = 0.0081`). The smaller overall gain over v1.0-layout is **+0.68 points** (`p = 0.3453`). Results include refinement informed by earlier test failures and should not be treated as an untouched holdout or as certification of the current source checkout.

**[Full results and downloads](evaluation/README.md)** · [Methodology and limitations](evaluation/METHODOLOGY.md) · [Leaderboard CSV](evaluation/results/leaderboard.csv) · [Paper figures and captions](evaluation/figures/README.md)

## How it works

```mermaid
flowchart LR
  A[Paper ingestion] --> B[Chunking and indexes]
  Q[Research question] --> P[Plan and decomposition]
  B --> R[Hybrid retrieval and reranking]
  P --> R
  R --> E[Evidence selection]
  E --> G[Reasoning and streaming]
  G --> V[Citation binding and verification]
  V --> U[Web workspace or extension]
```

The workflow combines lexical and dense retrieval, fusion, reranking, evidence selection, and bounded answer correction. The provider client accepts configurable chat, vision, embedding, and reranking identifiers. Local mock mode supports offline development and tests. Source links make claims inspectable; important conclusions still need to be checked against the papers.

## Start locally

Use **Python 3.11+** and **Node.js 22+**. From the repository root:

```bash
python -m pip install -e '.[dev]'
npm --prefix web ci
npm --prefix extension ci
cp .env.example .env
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In another terminal, run `npm --prefix web run dev`. See [local setup and configuration](docs/setup.md) for provider settings, extension builds, and offline checks.

## Explore the project

| Path | Purpose |
|---|---|
| [`web/`](web/) | Research and reading workspace |
| [`backend/app/`](backend/app/) | FastAPI service, paper ingestion, and research pipeline |
| [`extension/`](extension/) | Optional Chrome side panel for arXiv pages |
| [`research/`](research/) | Research and evaluation code |
| [`evaluation/`](evaluation/) | Published result artifacts, paired scores, and paper figures |
| [`docs/`](docs/README.md) | Setup, architecture, and usage documentation |

Semagist is in public release preparation. The current source still contains legacy billing and administration paths that require review before deployment or publication.
