# Architecture and research workflow

`backend/app/` contains the FastAPI API, SQLite persistence, paper ingestion, retrieval, agent execution, and provider client. `web/` contains the React reading workspace. `extension/` contains the Chrome side panel and arXiv page integration. `research/` contains dataset and evaluation code.

A question is scoped and planned before retrieval. The retrieval path combines BM25 and dense candidates, fuses ranks, and reranks passages. The agent selects a bounded evidence context, generates an answer, binds citations to source material, and performs a verification and correction pass. Run state and streamed progress are persisted for reconnection.

The live provider is configured through environment variables. Mock providers are used for offline tests. No benchmark or performance claim is implied by the presence of evaluation code.
