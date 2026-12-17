<p align="center">
  <a href="https://semagist.com">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="branding/semagist-lockup-dark.svg">
      <img src="branding/semagist-lockup.svg" alt="Semagist" width="320">
    </picture>
  </a>
</p>

<h1 align="center">Read the paper. Check the evidence.</h1>

<p align="center">
  Search scientific papers, ask about a figure or equation, and follow each citation back to the text.<br>
  Keep the passages that matter in your research notebook.
</p>

<p align="center">
  <a href="https://semagist.com"><strong>Open Semagist ↗</strong></a> &nbsp; · &nbsp;
  <a href="https://huggingface.co/datasets/TruongDat05/ArxivResearchBench"><img src="branding/hugging-face.svg" width="23" alt="Hugging Face"> <strong>ArxivResearchBench</strong></a> &nbsp; · &nbsp;
  <a href="#architecture">Architecture</a> &nbsp; · &nbsp;
  <a href="#benchmark-results">Results</a> &nbsp; · &nbsp;
  <a href="LICENSE">MIT License</a>
</p>

<p align="center">
  <a href="https://raw.githubusercontent.com/TruongDat05/Semagist/main/docs/media/Semagist-research-tour-v3.mp4">
    <picture>
      <source srcset="docs/media/research-tour.avif" type="image/avif">
      <img src="docs/media/research-tour.webp" width="100%" alt="A Semagist research session, from finding a paper to saving an annotated equation">
    </picture>
  </a>
  <br>
  <a href="https://raw.githubusercontent.com/TruongDat05/Semagist/main/docs/media/Semagist-research-tour-v3.mp4"><strong>Open the full-resolution tour ↗</strong></a> &nbsp; · &nbsp; 51 seconds · 1080p · 60 FPS
</p>

## Follow one question through Semagist

> Why do the authors divide attention scores by the square root of the key dimension?

| In the tour | Try it yourself |
| --- | --- |
| **Find the paper** | Search for self-attention and open *Attention Is All You Need*. Check which edition you are reading. |
| **Ask in context** | Select the equation or attach a figure. Ask a focused question in Normal mode, or use Deep Research to compare explanations across papers. |
| **Check the answer** | Follow a citation to its supporting passage. Look for the authors’ reasoning about dot products and the softmax function. |
| **Keep the evidence** | Highlight the passage, save the equation and add your own explanation to the notebook. |

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/system-architecture-dark.svg">
  <img src="docs/media/system-architecture.svg" width="100%" alt="Semagist system architecture: the web workspace and Chrome extension call a shared FastAPI service. The research agent uses indexed evidence, SQLite and bounded caches, configured model providers, and permitted academic sources.">
</picture>

The web workspace and Chrome side panel share one FastAPI backend. Paper ingestion preserves source identifiers; retrieval combines configured lexical, dense, rank-fusion and reranking stages. The agent works within the user's paper access and source scope.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/research-flow-dark.svg">
  <img src="docs/media/research-flow.svg" width="100%" alt="Research execution: admit a request, plan its scope, retrieve evidence, then branch into Normal streaming with citation checks or Deep drafting with a claim audit. Conditional recovery precedes finalization and persistence.">
</picture>

**Normal** streams a draft, binds citations to admitted evidence, and can retrieve and revise once when the result is partial. **Deep Research** drafts a synthesis, audits claims, and can edit or retrieve and revise before binding citations. Citation binding checks source references; a revised Deep answer is not automatically claim-audited again.

Both paths save answer blocks, evidence and verification metadata. SSE carries live progress; reconnecting clients recover saved run state rather than replaying draft tokens. Requests can also end with clarification, refusal, a partial answer or a technical failure.

[Architecture guide](docs/architecture.md) · [Diagram sources and code map](docs/media/diagrams.md) · [Research agent](backend/app/agent/) · [Retrieval](backend/app/retrieval/)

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

<details>
<summary>Literature Discovery results and statistical limitations</summary>

### Literature Discovery

![Literature Discovery test ablation on 98 questions: quality and pass rate, alongside any and major hallucination flag counts.](evaluation/figures/discovery_ablation.svg)

On 98 Discovery questions, final v1.0 improves quality from **82.35% to 89.14%** versus v1.0-base, with **zero observed hallucination flags**. A separate 48-question Discovery validation check records **89.69% quality** and **71.88% pass rate**. Zero flags describe these observed subsets and do not guarantee error-free answers.

The overall test gain over v1.0-base is **+2.36 percentage points** (reported paired `p = 0.0081`). The smaller overall gain over v1.0-layout is **+0.68 points** (`p = 0.3453`). Results include refinement informed by earlier test failures and should not be treated as an untouched holdout or as certification of the current source checkout.

**[Full results and downloads](evaluation/README.md)** · [Methodology and limitations](evaluation/METHODOLOGY.md) · [Leaderboard CSV](evaluation/results/leaderboard.csv) · [Paper figures and captions](evaluation/figures/README.md)

</details>

## Dataset

<a href="https://huggingface.co/datasets/TruongDat05/ArxivResearchBench"><img src="branding/hugging-face.svg" alt="Hugging Face" width="50" align="left"></a>

**[ArxivResearchBench on Hugging Face ↗](https://huggingface.co/datasets/TruongDat05/ArxivResearchBench)**<br>
Explore questions that start with supplied papers and questions that require finding relevant literature.

<br clear="left">

## Explore the project

| Path | Purpose |
|---|---|
| [`web/`](web/) | Research and reading workspace |
| [`backend/app/`](backend/app/) | FastAPI service, paper ingestion, and research pipeline |
| [`extension/`](extension/) | Optional Chrome side panel for arXiv pages |
| [`research/`](research/) | Research and evaluation code |
| [`evaluation/`](evaluation/) | Published result artifacts, paired scores, and paper figures |
| [`docs/`](docs/README.md) | Setup, architecture, and usage documentation |

## License

Semagist source code is available under the [MIT License](LICENSE). Third-party assets retain their own terms, including the [Hugging Face logo](https://huggingface.co/brand). See the dataset card for dataset terms.
