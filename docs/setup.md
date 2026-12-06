# Local setup

Use Python 3.11+ and Node.js 22+. From the repository root:

```bash
python -m pip install -e '.[dev]'
npm --prefix web ci
npm --prefix extension ci
cp .env.example .env
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

For web development, run `npm --prefix web run dev` in another terminal. Build the web app with `npm --prefix web run build`. Build the unpacked extension with `npm --prefix extension run build`; set `BACKEND_URL` to an HTTPS backend origin for a remote build. Do not use a live provider key while running offline tests.

Set `MOCK_PROVIDERS=false`, `API_URL`, `API_KEY`, `CHAT_MODEL`, `VISION_MODEL`, `EMBEDDING_MODEL`, and `RERANKER_MODEL` for a compatible provider. Use model identifiers supported by your provider. Keep `.env` and database files local.

Run the offline checks with `python -m pytest -q backend/tests research/tests`, `npm --prefix web test`, and `npm --prefix extension test`.
