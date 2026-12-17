# Local setup

Use Python 3.11+ and Node.js 22+. From the repository root:

```bash
python -m pip install -e '.[dev]'
npm --prefix web ci
npm --prefix extension ci
test -e .env || cp .env.example .env
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

For web development, run `npm --prefix web run dev` in another terminal. Build the web app with `npm --prefix web run build`. Build the unpacked extension with `npm --prefix extension run build`; set `BACKEND_URL` to an HTTPS backend origin for a remote build. Do not use a live provider key while running offline tests.

Set `MOCK_PROVIDERS=false`, `API_URL`, `API_KEY`, `CHAT_MODEL`, `VISION_MODEL`, `EMBEDDING_MODEL`, and `RERANKER_MODEL` for a compatible provider. Use model identifiers supported by your provider. Keep `.env` and database files local.

Run the offline checks with `python -m pytest -q backend/tests research/tests`, `npm --prefix web test`, and `npm --prefix extension test`.

## Optional research features

The example configuration enables STEM metadata discovery and local reading of eligible arXiv HTML editions. OpenAlex and Crossref are opt-in. Discovery can make public metadata requests even with mock inference enabled. The offline test suite blocks network connections.

Full workspace access is disabled by default. Set `SEMAGIST_ARXIV_WORKSPACE_ACCESS=true` only for a workspace authorized to process arXiv content, including indexing, quotation and transmission to configured providers. This broad switch enables those actions across arXiv editions. Leave it off for edition-specific grants.

Use `DEEP_CHAT_MODEL` to select a separate Deep Research generator. A blank value uses the regular chat model. Configure each optional vision or retrieval endpoint and its key together. Leave both blank to reuse the chat connection. The decision service requires its own complete endpoint URL, key and model. It accepts structured state and questions and returns a probability per question. Leave all three blank to use local routing.

PDF text and table extraction use the local `pdftotext` executable from Poppler. Install it to enable the PDF fallback. Background arXiv index sync is optional and requires `ARXIV_LOCAL_INDEX_ENABLED=true` with live providers. Leave it disabled for the lightweight local setup.
