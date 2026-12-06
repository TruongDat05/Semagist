# Semagist

**Read scientific papers with evidence in view.** Semagist brings paper discovery, reading, notes, and source-linked research answers into one workspace. It includes a web app, a FastAPI backend, and an optional Chrome extension for arXiv HTML papers.

## What it does

- Ingests paper text, equations, and figures for research questions.
- Plans and decomposes questions, then combines lexical and dense retrieval with fusion and reranking.
- Selects evidence and manages context for normal and Deep Research across papers.
- Streams answers with source links, verification, and a bounded correction step.
- Keeps reading notes and annotations alongside the paper.

Source links make claims inspectable; they do not guarantee that every generated statement is correct.

## How the research flow works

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

The provider client accepts configurable chat, vision, embedding, and reranking identifiers. Local mock mode supports offline development and tests. The research pipeline and evaluation code live in [`backend/app/`](backend/app/) and [`research/`](research/).

## See Semagist

Screenshots, a demonstration video, and an official website have not been verified for Semagist.

## Documentation

- [Local setup and configuration](docs/setup.md)
- [Architecture and research workflow](docs/architecture.md)
- [Using the workspace and extension](docs/usage.md)

Semagist is under public release preparation. The current code still contains legacy billing and administration paths and requires further review before publication.
