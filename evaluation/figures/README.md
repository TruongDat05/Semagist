# Paper figures

All figures are 6.75 inches wide, suitable for a full-width `figure*` in a two-column paper. Use PDF for LaTeX; SVG is available for vector editing and Markdown, with 400-DPI PNG previews for other tools. PDF fonts are embedded and SVG text is outlined. Scale proportionally to preserve typography. For a single-column figure, adapt the source layout rather than shrinking the full-width figure.

| Figure | Vector PDF | Vector SVG | PNG preview |
|---|---|---|---|
| Benchmark comparison | [PDF](benchmark_progression.pdf) | [SVG](benchmark_progression.svg) | [PNG](benchmark_progression.png) |
| Discovery ablation | [PDF](discovery_ablation.pdf) | [SVG](discovery_ablation.svg) | [PNG](discovery_ablation.png) |
| Validation comparison | [PDF](validation_comparison.pdf) | [SVG](validation_comparison.svg) | [PNG](validation_comparison.png) |

## Suggested captions

**Benchmark comparison.** Recorded ArxivResearchBench test results on the same 400 questions (302 Provided Papers and 98 Literature Discovery; 200 Normal and 200 Deep Research). Solid bars show normalized quality and hatched bars show pass rate. Protocol A contains the historical baseline comparison; Protocol B contains the four-way architecture ablation. The base outputs were graded under both protocols as a bridge; this does not establish protocol equivalence. Failed responses remain in the denominators. Results include test-informed refinement; see the methodology for selection history.

**Discovery ablation.** Literature Discovery test results for four configurations on 98 questions under Protocol B. The left panel reports quality and pass rate; the right panel reports the number of responses flagged for any or major hallucination. Major flags are a subset of any flags and the bars are not additive. The final v1.0 run has zero observed hallucination flags and zero failed responses in this subset, including 17 partial responses. These observations do not guarantee error-free answers on unseen data.

**Validation comparison.** Recorded Literature Discovery validation results for v1.0-layout and Semagist v1.0 on 48 questions (17 Normal, 31 Deep Research), scored under Protocol B. Quality improves by 6.33 percentage points overall and pass rate by 12.50 points; the reported two-sided paired quality-test p-value is approximately 0.00065. All, Normal, and Deep Research are overlapping views of the same validation subset, not independent replications. This validation check preceded the final test rerun after test-informed refinement.

## LaTeX

Copy the PDFs into your paper's figure directory, then use `graphicx`:

```latex
\usepackage{graphicx}

\begin{figure*}[t]
  \centering
  \includegraphics[width=\textwidth]{figures/benchmark_progression.pdf}
  \caption{Recorded ArxivResearchBench test results on 400 questions.
  Solid bars show quality; hatched bars show pass rate. Protocols A
  and B are shown separately; the base bridge does not establish
  protocol equivalence. Failed responses remain in the averages.
  Results include test-informed refinement.}
  \label{fig:arxiv-benchmark}
\end{figure*}
```

Regenerate from the repository root with `python3 evaluation/scripts/generate_figures.py`. Plotting dependencies are listed in [`../requirements.txt`](../requirements.txt). After intentional changes, run `python3 evaluation/scripts/verify_results.py --refresh-manifest`, then verify again without the flag. Source-data hashes are recorded in [`provenance.json`](provenance.json).
