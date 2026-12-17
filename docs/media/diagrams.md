# Architecture diagrams

The README embeds two static SVGs, with explicit light and dark variants. Each SVG has an editable, self-contained HTML source beside it.

| View | Light source | Dark source |
|---|---|---|
| System architecture | [HTML](system-architecture.html) · [SVG](system-architecture.svg) | [HTML](system-architecture-dark.html) · [SVG](system-architecture-dark.svg) |
| Research execution | [HTML](research-flow.html) · [SVG](research-flow.svg) | [HTML](research-flow-dark.html) · [SVG](research-flow-dark.svg) |

## Code map

These diagrams describe the current source workflow, not a deployment topology or a benchmark configuration.

| Diagram element | Implementation |
|---|---|
| Shared service, API routes, website mount | [`main.py`](../../backend/app/main.py), [`routes/`](../../backend/app/routes/) |
| Ingest, chunk, persist | [`ingest.py`](../../backend/app/ingest.py), [`chunking.py`](../../backend/app/retrieval/chunking.py), [`paper_store.py`](../../backend/app/cache/paper_store.py) |
| Retrieval, rank fusion, configured reranking | [`hybrid.py`](../../backend/app/retrieval/hybrid.py), [`client.py`](../../backend/app/providers/client.py) |
| Run admission, task execution, final persistence | [`runs.py`](../../backend/app/agent/runs.py) |
| Scope rules, optional decider, planner | [`scope.py`](../../backend/app/agent/scope.py), [`decision.py`](../../backend/app/agent/decision.py) |
| Normal / Deep answering, bounded recovery | [`self_healing.py`](../../backend/app/agent/self_healing.py), [`verification.py`](../../backend/app/agent/verification.py) |
| Academic discovery and permitted supplemental reading | [`research.py`](../../backend/app/agent/research.py), [`scholarly.py`](../../backend/app/retrieval/scholarly.py), [`external_fulltext.py`](../../backend/app/retrieval/external_fulltext.py) |
| SQLite, derived RAM caches | [`db.py`](../../backend/app/core/db.py), [`runtime.py`](../../backend/app/cache/runtime.py) |
| SSE and reconnect | [`routes/agent.py`](../../backend/app/routes/agent.py), [`reader-api.ts`](../../web/src/reader-api.ts) |
| Edition permissions | [`policy/`](../../backend/app/policy/) |

## Reading the diagrams

- Architecture arrows show calls or access, rather than every response or write. The evidence component groups ingestion, indexing, retrieval and supplemental source reads. The agent initiates scholarly discovery through its research helpers; the standalone retrieval endpoint searches indexed content.
- Configured model providers combine chat/vision and embedding/reranking adapters in one logical box; they may use separate endpoints. No provider identity or production setting is implied.
- SQLite stores durable records and derived chunks/vectors; bounded RAM caches hold reusable derived objects. The selective local PDF/page cache is omitted from the overview.
- `deep_research` chooses the execution branch. It is separate from response depth. Normal can still use a larger evidence or answer budget.
- Recovery is conditional, budget-limited work within each branch. Deep revisions are citation-bound but do not receive another claim audit automatically. Citation binding does not certify scientific correctness.
- Early refusal, clarification, cancellation and technical failure are outside the main answer path. Run progress is persisted during execution; answer blocks, evidence and verification metadata are saved at finalization. Draft token deltas are transient.

## Visual system and editing

Colors follow `web/src/styles.css`: light paper `#faf8f5`, ink `#1b1917`, focus `#1d4ed8`; dark paper `#0f141c`, ink `#eef2f8`, focus `#93baff`. Orthogonal arrows, flat borders and two focal branch panels keep the execution view readable. The figures use a 960px-wide document frame; the HTML provides local horizontal scrolling on narrow screens.

Typography declares Inter, Playfair Display and Geist Mono with Arial, Georgia and system monospace fallbacks. The sources and SVGs make no font or network requests; previews were reviewed with the fallback faces. This is a color-matched diagram skin, not an exact reproduction of the website's self-hosted typography.

Edit a source HTML file, then export with the installed `diagram-design` helper:

```bash
python3 /path/to/diagram-design/scripts/export_svg.py docs/media/system-architecture.html --system-fonts
```

Repeat for the corresponding dark source and execution sources. Keep the SVG title and description IDs in sync with each filename. Existing PNG diagrams are retained as older assets; the README references the SVGs above.
