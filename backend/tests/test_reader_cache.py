"""Reader cache, coalescing, bounded parse gate, error handling, and content integrity tests."""
from __future__ import annotations

import asyncio
import hashlib
import threading
import time

from bs4 import BeautifulSoup
from fastapi import HTTPException
import httpx
import pytest

from backend.app import catalog_reader
from backend.app.cache.runtime import DerivedCache, pool
from backend.app.catalog import CatalogPaper, Document
from backend.app.core.db import transaction
from backend.app.main import app


def _make_paper(paper_id: str = "2410.12345v2", title: str = "Test Paper") -> CatalogPaper:
    return CatalogPaper(
        id=paper_id,
        title=title,
        authors=["Author A"],
        abstract="Abstract text.",
        published="2024-10-10T00:00:00Z",
        categories=["cs.AI"],
        primary_category="cs.AI",
        html_url=f"https://arxiv.org/html/{paper_id}",
        abstract_url=f"https://arxiv.org/abs/{paper_id}",
    )


def _rich_html(paper_id: str = "2410.12345v2", marker: str = "alpha") -> str:
    return f'''<article class="ltx_document">
    <section class="ltx_abstract" id="abs"><h2>Abstract</h2>
      <p class="ltx_p" id="abs.p1">Paper {marker} examines <math alttext="x^2 + y^2"><msup><mi>x</mi><mn>2</mn></msup></math>
      with citation <a class="ltx_ref" href="#bib.bib1">[1]</a>.</p>
    </section>
    <section class="ltx_section" id="S1"><h2>1 Method</h2>
      <p class="ltx_p" id="S1.p1">Detailed derivation for {marker} with enough text for retrieval indexing.
      <span class="ltx_note" id="note1"><sup>1</sup><span class="ltx_note_outer">Complete footnote for {marker}.</span></span></p>
      <figure id="S1.F1">
        <img src="{paper_id}/Figures/plot.png" alt="Plot">
        <object type="image/svg+xml" data="{paper_id}/vector.svg" width="320" height="160"></object>
        <svg viewBox="0 0 10 10"><image href="{paper_id}/chart.png" width="20" height="10"/></svg>
        <figcaption>Figure 1: System architecture for {marker}.</figcaption>
      </figure>
    </section>
    <section class="ltx_bibliography"><ol><li id="bib.bib1">Reference One ({marker}).</li></ol></section>
    </article>'''


@pytest.mark.asyncio
async def test_reader_cache_hit_miss_and_ttl_expiry(monkeypatch):
    paper = _make_paper("2410.12345v2")
    body = _rich_html("2410.12345v2", "v2")
    parse_count = 0
    fetch_count = 0
    now = 1_700_000_000.0
    mono = 100.0

    async def fake_paper(pid: str) -> CatalogPaper:
        return paper

    async def fake_fetch(url: str, params=None, ttl: int = 900) -> Document:
        nonlocal fetch_count
        fetch_count += 1
        state = "live" if fetch_count == 1 else "cached"
        return Document(body=body, fetched_at=now, state=state)

    orig_parse = catalog_reader.parse_reader

    def counted_parse(*args, **kwargs):
        nonlocal parse_count
        parse_count += 1
        return orig_parse(*args, **kwargs)

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper)
    monkeypatch.setattr(catalog_reader, "fetch_document", fake_fetch)
    monkeypatch.setattr(catalog_reader, "parse_reader", counted_parse)
    monkeypatch.setattr("backend.app.cache.runtime.time.monotonic", lambda: mono)

    first = await catalog_reader.get_reader("2410.12345v2")
    assert first.cache_status == "live"
    assert parse_count == 1

    second = await catalog_reader.get_reader("2410.12345v2")
    assert second.cache_status == "cached"
    assert parse_count == 1
    assert second.content_html == first.content_html
    assert second.ingest == first.ingest

    mono += catalog_reader._reader_cache.ttl + 1
    third = await catalog_reader.get_reader("2410.12345v2")
    assert third.cache_status == "cached"
    assert parse_count == 2


@pytest.mark.asyncio
async def test_reader_cache_enforces_entry_and_byte_limits_and_oversized_entry(monkeypatch):
    bodies = {f"2410.0000{i}v1": _rich_html(f"2410.0000{i}v1", f"p{i}") for i in range(1, 5)}
    parse_count = 0

    async def fake_paper(pid: str) -> CatalogPaper:
        return _make_paper(pid)

    async def fake_fetch(url: str, params=None, ttl: int = 900) -> Document:
        pid = url.rsplit("/", 1)[-1]
        return Document(body=bodies[pid], fetched_at=1_700_000_000.0, state="cached")

    orig_parse = catalog_reader.parse_reader

    def counted_parse(*args, **kwargs):
        nonlocal parse_count
        parse_count += 1
        return orig_parse(*args, **kwargs)

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper)
    monkeypatch.setattr(catalog_reader, "fetch_document", fake_fetch)
    monkeypatch.setattr(catalog_reader, "parse_reader", counted_parse)
    monkeypatch.setattr(catalog_reader._reader_cache, "max_entries", 2)

    await catalog_reader.get_reader("2410.00001v1")
    await catalog_reader.get_reader("2410.00002v1")
    # Touch 1 so 2 becomes least recently used.
    await catalog_reader.get_reader("2410.00001v1")
    assert parse_count == 2

    await catalog_reader.get_reader("2410.00003v1")
    assert parse_count == 3
    assert len(catalog_reader._reader_cache) == 2

    # 1 is still cached; 2 was evicted and must re-parse.
    await catalog_reader.get_reader("2410.00001v1")
    assert parse_count == 3
    await catalog_reader.get_reader("2410.00002v1")
    assert parse_count == 4

    # Byte cap enforcement + oversized document safety.
    monkeypatch.setattr(catalog_reader._reader_cache, "max_entries", 10)
    monkeypatch.setattr(catalog_reader._reader_cache, "max_bytes", 100)
    doc = await catalog_reader.get_reader("2410.00004v1")
    assert doc.paper.id == "2410.00004v1"
    assert pool.bytes <= pool.budget
    assert len(catalog_reader._reader_cache) == 2


@pytest.mark.asyncio
async def test_reader_cache_evicts_lru_when_cumulative_bytes_exceed_reader_limit(monkeypatch):
    bodies = {f"2410.0000{i}v1": _rich_html(f"2410.0000{i}v1", f"bytes{i}") for i in range(1, 5)}
    parse_count = 0
    other_cache = DerivedCache("other-ns")
    other_cache["keep"] = b"x" * 1024

    async def fake_paper(pid: str) -> CatalogPaper:
        return _make_paper(pid)

    async def fake_fetch(url: str, params=None, ttl: int = 900) -> Document:
        pid = url.rsplit("/", 1)[-1]
        return Document(body=bodies[pid], fetched_at=1_700_000_000.0, state="cached")

    orig_parse = catalog_reader.parse_reader

    def counted_parse(*args, **kwargs):
        nonlocal parse_count
        parse_count += 1
        return orig_parse(*args, **kwargs)

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper)
    monkeypatch.setattr(catalog_reader, "fetch_document", fake_fetch)
    monkeypatch.setattr(catalog_reader, "parse_reader", counted_parse)
    monkeypatch.setattr(pool, "budget", 64 * 1024 * 1024)
    monkeypatch.setattr(catalog_reader._reader_cache, "max_entries", 100)

    def reader_bytes() -> int:
        with pool.lock:
            return sum(size for (ns, _), (_, size, _) in pool.items.items() if ns == "reader")

    try:
        await catalog_reader.get_reader("2410.00001v1")
        assert parse_count == 1
        entry_bytes = reader_bytes()
        assert entry_bytes > 0

        # Allow 2 normal entries, but strictly less than 3 entries combined.
        limit_bytes = int(entry_bytes * 2.4)
        monkeypatch.setattr(catalog_reader._reader_cache, "max_bytes", limit_bytes)

        await catalog_reader.get_reader("2410.00002v1")
        assert parse_count == 2
        assert len(catalog_reader._reader_cache) == 2
        assert reader_bytes() <= limit_bytes

        # Touch 1 so 2 becomes least recently used.
        await catalog_reader.get_reader("2410.00001v1")
        assert parse_count == 2

        # Adding 3 pushes cumulative bytes past reader max_bytes and must evict 2 (LRU),
        # while keeping global pool budget large and leaving other namespaces untouched.
        await catalog_reader.get_reader("2410.00003v1")
        assert parse_count == 3
        assert len(catalog_reader._reader_cache) == 2
        assert reader_bytes() <= limit_bytes
        assert other_cache["keep"] == b"x" * 1024

        # 1 stayed cached; 2 was evicted and must re-parse (evicting 3).
        await catalog_reader.get_reader("2410.00001v1")
        assert parse_count == 3
        await catalog_reader.get_reader("2410.00002v1")
        assert parse_count == 4
        assert len(catalog_reader._reader_cache) == 2
        assert reader_bytes() <= limit_bytes
    finally:
        other_cache.clear()


@pytest.mark.asyncio
async def test_reader_cache_key_binds_version_source_body_and_parser_version(monkeypatch):
    current_version = "2410.12345v1"
    current_body = _rich_html("2410.12345v1", "body-one")
    parse_count = 0

    async def fake_paper(pid: str) -> CatalogPaper:
        return _make_paper(pid)

    async def fake_fetch(url: str, params=None, ttl: int = 900) -> Document:
        return Document(body=current_body, fetched_at=1_700_000_000.0, state="live")

    orig_parse = catalog_reader.parse_reader

    def counted_parse(*args, **kwargs):
        nonlocal parse_count
        parse_count += 1
        return orig_parse(*args, **kwargs)

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper)
    monkeypatch.setattr(catalog_reader, "fetch_document", fake_fetch)
    monkeypatch.setattr(catalog_reader, "parse_reader", counted_parse)

    doc_v1 = await catalog_reader.get_reader(current_version)
    assert parse_count == 1 and doc_v1.ingest.version == "v1"

    # Different version misses cache.
    doc_v2 = await catalog_reader.get_reader("2410.12345v2")
    assert parse_count == 2 and doc_v2.ingest.version == "v2"

    # Changed source HTML body for same version misses cache.
    current_body = _rich_html("2410.12345v1", "body-two")
    doc_v1_updated = await catalog_reader.get_reader("2410.12345v1")
    assert parse_count == 3 and "body-two" in doc_v1_updated.content_html

    # Bumped parser version misses cache and reflects new parser_version.
    monkeypatch.setattr(catalog_reader, "PARSER_VERSION", "web-html-1.4")
    doc_v1_new_parser = await catalog_reader.get_reader("2410.12345v1")
    assert parse_count == 4 and doc_v1_new_parser.ingest.parser_version == "web-html-1.4"


@pytest.mark.asyncio
async def test_reader_coalesces_duplicate_and_alias_requests(monkeypatch):
    paper = _make_paper("2410.12345v2")
    body = _rich_html("2410.12345v2", "coalesced")
    paper_calls = fetch_calls = parse_calls = 0
    gate = asyncio.Event()

    async def fake_paper(pid: str) -> CatalogPaper:
        nonlocal paper_calls
        paper_calls += 1
        await gate.wait()
        return paper

    async def fake_fetch(url: str, params=None, ttl: int = 900) -> Document:
        nonlocal fetch_calls
        fetch_calls += 1
        return Document(body=body, fetched_at=1_700_000_000.0, state="live")

    orig_parse = catalog_reader.parse_reader

    def counted_parse(*args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return orig_parse(*args, **kwargs)

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper)
    monkeypatch.setattr(catalog_reader, "fetch_document", fake_fetch)
    monkeypatch.setattr(catalog_reader, "parse_reader", counted_parse)

    tasks = [asyncio.create_task(catalog_reader.get_reader("2410.12345v2")) for _ in range(10)]
    await asyncio.sleep(0.01)
    gate.set()
    docs = await asyncio.gather(*tasks)
    assert len(docs) == 10
    assert paper_calls == 1 and fetch_calls == 1 and parse_calls == 1

    # Concurrent unversioned and versioned requests resolving to same paper/body share parse.
    catalog_reader._reader_cache.clear()
    parse_calls = 0
    gate.clear()
    t_unver = asyncio.create_task(catalog_reader.get_reader("2410.12345"))
    t_ver = asyncio.create_task(catalog_reader.get_reader("2410.12345v2"))
    # Give both coroutines a turn to start before releasing metadata gate.
    await asyncio.sleep(0.01)
    gate.set()
    d1, d2 = await asyncio.gather(t_unver, t_ver)
    assert d1.paper.id == d2.paper.id == "2410.12345v2"
    assert parse_calls == 1


@pytest.mark.asyncio
async def test_reader_cancellation_semantics(monkeypatch):
    paper = _make_paper("2410.12345v2")
    body = _rich_html("2410.12345v2", "cancel")

    async def fake_paper(pid: str) -> CatalogPaper:
        return paper

    # 1. Cancelling one of two shared waiters does not cancel the shared fetch/parse or break HTTP pool.
    fetch_started = asyncio.Event()
    fetch_release = asyncio.Event()

    async def slow_fetch(url: str, params=None, ttl: int = 900) -> Document:
        fetch_started.set()
        await fetch_release.wait()
        return Document(body=body, fetched_at=1_700_000_000.0, state="live")

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper)
    monkeypatch.setattr(catalog_reader, "fetch_document", slow_fetch)

    w1 = asyncio.create_task(catalog_reader.get_reader("2410.12345v2"))
    w2 = asyncio.create_task(catalog_reader.get_reader("2410.12345v2"))
    await fetch_started.wait()
    w1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await w1
    fetch_release.set()
    doc2 = await w2
    assert doc2.paper.id == "2410.12345v2"

    # 2. Cancelling last waiter while queued in _parse_gate skips parse_reader and clears queue.
    catalog_reader._reader_cache.clear()
    monkeypatch.setattr(catalog_reader._parse_gate, "max_concurrent", 1)
    monkeypatch.setattr(catalog_reader._parse_gate, "max_queued", 2)

    async def fake_paper_by_id(pid: str) -> CatalogPaper:
        return _make_paper(pid)

    async def fast_fetch(url: str, params=None, ttl: int = 900) -> Document:
        return Document(body=_rich_html(url.rsplit("/", 1)[-1], url), fetched_at=1_700_000_000.0, state="live")

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper_by_id)
    monkeypatch.setattr(catalog_reader, "fetch_document", fast_fetch)

    holder_entered = threading.Event()
    holder_release = threading.Event()
    seen_ids: list[str] = []
    orig_parse = catalog_reader.parse_reader

    def blocking_parse(p, b, f, s):
        seen_ids.append(p.id)
        if p.id == "2410.00001v1":
            holder_entered.set()
            holder_release.wait(timeout=5)
        return orig_parse(p, b, f, s)

    monkeypatch.setattr(catalog_reader, "parse_reader", blocking_parse)

    holder_task = asyncio.create_task(catalog_reader.get_reader("2410.00001v1"))
    await asyncio.to_thread(holder_entered.wait, 5)
    queued_task = asyncio.create_task(catalog_reader.get_reader("2410.00002v1"))
    await asyncio.sleep(0.02)
    assert catalog_reader._parse_gate.active == 1
    assert catalog_reader._parse_gate.queued == 1

    queued_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await queued_task
    assert catalog_reader._parse_gate.queued == 0

    # 3. Cancelling the only waiter while parse_reader is already running returns CancelledError
    # immediately, keeps the active slot occupied until the worker thread exits, then releases it.
    holder_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await holder_task
    assert catalog_reader._parse_gate.active == 1

    holder_release.set()
    for _ in range(50):
        if catalog_reader._parse_gate.active == 0:
            break
        await asyncio.sleep(0.01)
    assert catalog_reader._parse_gate.active == 0
    assert seen_ids == ["2410.00001v1"]


@pytest.mark.asyncio
async def test_parse_gate_bounds_concurrency_and_allows_cached_hits_under_saturation(monkeypatch):
    monkeypatch.setattr(catalog_reader._parse_gate, "max_concurrent", 2)
    monkeypatch.setattr(catalog_reader._parse_gate, "max_queued", 2)

    async def fake_paper(pid: str) -> CatalogPaper:
        return _make_paper(pid)

    async def fake_fetch(url: str, params=None, ttl: int = 900) -> Document:
        pid = url.rsplit("/", 1)[-1]
        return Document(body=_rich_html(pid, pid), fetched_at=1_700_000_000.0, state="cached")

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper)
    monkeypatch.setattr(catalog_reader, "fetch_document", fake_fetch)

    # Warm one paper first.
    warm = await catalog_reader.get_reader("2410.00099v1")
    assert warm.paper.id == "2410.00099v1"

    lock = threading.Lock()
    active = peak = 0
    both_running = threading.Event()
    release = threading.Event()
    orig_parse = catalog_reader.parse_reader

    def slow_parse(p, b, f, s):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            if active == 2:
                both_running.set()
        try:
            release.wait(timeout=5)
            return orig_parse(p, b, f, s)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(catalog_reader, "parse_reader", slow_parse)

    # Launch 6 distinct cold papers concurrently (2 active + 2 queued = 4 ok, 2 overflow = 503).
    cold_tasks = [asyncio.create_task(catalog_reader.get_reader(f"2410.0000{i}v1")) for i in range(1, 7)]
    await asyncio.to_thread(both_running.wait, 5)
    # Yield briefly so the remaining 4 tasks settle into queue vs 503 rejection.
    await asyncio.sleep(0.03)

    # Under full saturation, cached paper still returns immediately without waiting for _parse_gate.
    t0 = time.perf_counter()
    warm_hit = await asyncio.wait_for(catalog_reader.get_reader("2410.00099v1"), timeout=0.5)
    assert warm_hit.paper.id == "2410.00099v1"
    assert (time.perf_counter() - t0) < 0.2

    release.set()
    results = await asyncio.gather(*cold_tasks, return_exceptions=True)
    ok = [r for r in results if isinstance(r, catalog_reader.ReaderDocument)]
    rejected = [r for r in results if isinstance(r, HTTPException)]
    assert peak == 2
    assert len(ok) == 4
    assert len(rejected) == 2
    assert all(exc.status_code == 503 and exc.headers.get("Retry-After") == "2" for exc in rejected)
    assert catalog_reader._parse_gate.active == 0
    assert catalog_reader._parse_gate.queued == 0


@pytest.mark.asyncio
async def test_reader_source_errors_never_cache_and_recover_cleanly(monkeypatch):
    paper = _make_paper("2410.12345v2")
    mode = "404"

    async def fake_paper(pid: str) -> CatalogPaper:
        if mode == "404":
            raise HTTPException(404, "Not found")
        if mode == "503":
            raise HTTPException(503, "Unavailable")
        return paper

    async def fake_fetch(url: str, params=None, ttl: int = 900) -> Document:
        if mode == "no_article":
            return Document(body="<html><body>No article</body></html>", fetched_at=1_700_000_000.0, state="live")
        if mode == "empty_text":
            return Document(body='<article class="ltx_document"><p>short</p></article>', fetched_at=1_700_000_000.0, state="live")
        return Document(body=_rich_html("2410.12345v2", "recovered"), fetched_at=1_700_000_000.0, state="live")

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper)
    monkeypatch.setattr(catalog_reader, "fetch_document", fake_fetch)

    for err_mode, expected_status in [("404", 404), ("503", 503), ("no_article", 502), ("empty_text", 502)]:
        mode = err_mode
        with pytest.raises(HTTPException) as exc:
            await catalog_reader.get_reader("2410.12345v2")
        assert exc.value.status_code == expected_status
        assert len(catalog_reader._reader_cache) == 0
        assert catalog_reader._parse_gate.active == 0
        assert catalog_reader._parse_gate.queued == 0

    mode = "ok"
    recovered = await catalog_reader.get_reader("2410.12345v2")
    assert "recovered" in recovered.content_html
    assert len(catalog_reader._reader_cache) == 1


@pytest.mark.asyncio
async def test_reader_endpoint_and_annotations_integrity_across_cache_miss_and_hit(monkeypatch):
    paper = _make_paper("2410.12345v2")
    body = _rich_html("2410.12345v2", "integrity")
    fetch_calls = 0

    async def fake_paper(pid: str) -> CatalogPaper:
        return paper

    async def fake_fetch(url: str, params=None, ttl: int = 900) -> Document:
        nonlocal fetch_calls
        fetch_calls += 1
        return Document(body=body, fetched_at=1_700_000_000.0, state="live" if fetch_calls == 1 else "cached")

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", fake_paper)
    monkeypatch.setattr(catalog_reader, "fetch_document", fake_fetch)

    token = "reader-integrity-token"
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with transaction() as conn:
        conn.execute("INSERT OR REPLACE INTO sessions (token_hash, owner_id) VALUES (?, ?)", (token_hash, "user-reader"))
    headers = {"Authorization": f"Bearer {token}"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r_cold = await client.get("/api/v1/catalog/papers/2410.12345v2/reader", headers=headers)
        r_warm = await client.get("/api/v1/catalog/papers/2410.12345v2/reader", headers=headers)
        assert r_cold.status_code == 200 and r_warm.status_code == 200
        cold = r_cold.json()
        warm = r_warm.json()

        assert cold["cache_status"] == "live"
        assert warm["cache_status"] == "cached"
        assert cold["content_html"] == warm["content_html"]
        assert cold["sections"] == warm["sections"]
        assert cold["ingest"] == warm["ingest"]

        soup = BeautifulSoup(warm["content_html"], "html.parser")
        # MathML + $...$ in ingest
        assert soup.select_one("math msup") is not None
        assert any("$x^2 + y^2$" in p["text"] for p in warm["ingest"]["paragraphs"])
        # Images (<img>, converted SVG <object>, <svg><image>)
        assert [img["src"] for img in soup.select("img")] == [
            "https://arxiv.org/html/2410.12345v2/Figures/plot.png",
            "https://arxiv.org/html/2410.12345v2/vector.svg",
        ]
        assert soup.select_one("svg image")["href"] == "https://arxiv.org/html/2410.12345v2/chart.png"
        fig_para = next(p for p in warm["ingest"]["paragraphs"] if p["source_locator"]["figure_label"] == "Figure 1")
        assert fig_para["source_locator"]["image_urls"] == [
            "https://arxiv.org/html/2410.12345v2/Figures/plot.png",
            "https://arxiv.org/html/2410.12345v2/vector.svg",
        ]
        # Citations + element anchors
        assert soup.select_one('a.ltx_ref[href="#pl-bib.bib1"]') is not None
        assert soup.select_one("#pl-bib\\.bib1") is not None
        for p in warm["ingest"]["paragraphs"]:
            assert soup.find(id=p["source_locator"]["element_id"]) is not None
        # Footnotes/notes
        note = soup.select_one(".ltx_note")
        assert note is not None and note["tabindex"] == "0" and note["role"] == "button"
        assert "Complete footnote" in soup.select_one(".ltx_note_outer").text

        # Annotations and reading-state stay functional against the cached Reader document
        section_id = warm["sections"][1]["id"]
        r_ann = await client.post(
            "/api/v1/annotations",
            headers=headers,
            json={
                "paper_key": "2410.12345v2",
                "kind": "note",
                "quote": "Detailed derivation for integrity",
                "start_offset": 10,
                "end_offset": 43,
                "body": "Verify this step",
                "color": "amber",
            },
        )
        assert r_ann.status_code == 201
        r_list = await client.get("/api/v1/annotations", headers=headers, params={"paper_key": "2410.12345v2"})
        assert r_list.status_code == 200 and len(r_list.json()) == 1

        r_state = await client.put(
            "/api/v1/annotations/reading-state",
            headers=headers,
            json={"paper_key": "2410.12345v2", "anchor": section_id, "scroll_ratio": 0.42, "font_size": 18},
        )
        assert r_state.status_code == 200
        r_get_state = await client.get("/api/v1/annotations/reading-state", headers=headers, params={"paper_key": "2410.12345v2"})
        assert r_get_state.status_code == 200
        assert r_get_state.json()["anchor"] == section_id
        assert r_get_state.json()["scroll_ratio"] == pytest.approx(0.42)


@pytest.mark.asyncio
async def test_html_and_reader_disk_cache_compression_reuse_and_corruption(monkeypatch):
    from backend.app import catalog
    from backend.app.retrieval.arxiv_gateway import gateway
    paper = _make_paper()
    html = _rich_html()
    catalog._cache_write(paper.html_url, html)
    with transaction() as db:
        stored = db.execute("SELECT payload FROM arxiv_catalog_cache WHERE cache_key=?", (paper.html_url,)).fetchone()[0]
    assert isinstance(stored, bytes) and len(stored) < len(html.encode())
    assert (await catalog.fetch_document(paper.html_url)).body == html

    parsed = await catalog_reader._load_reader(paper.id, paper)
    catalog_reader._reader_cache.clear()
    with gateway().db() as db:
        key, payload = db.execute("SELECT cache_key, payload FROM reader_docs").fetchone()
    assert isinstance(payload, bytes) and len(payload) < len(parsed.model_dump_json().encode())
    monkeypatch.setattr(catalog_reader, "parse_reader", lambda *_: pytest.fail("reparsed identical content"))
    assert (await catalog_reader._load_reader(paper.id, paper)).ingest == parsed.ingest
    with gateway().db() as db:
        db.execute("UPDATE reader_docs SET payload=?", (b"truncated",))
    assert gateway().cached_reader(key) is None
    with transaction() as db:
        db.execute("UPDATE arxiv_catalog_cache SET payload=? WHERE cache_key=?", (b"invalid", paper.html_url))
    assert catalog._cache_read(paper.html_url) is None
    monkeypatch.setattr("backend.app.policy.allowed", lambda *args: False)
    with pytest.raises(HTTPException) as error:
        await catalog_reader._load_reader(paper.id, paper)
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_metadata_only_reader_resolves_exact_html_on_demand(monkeypatch):
    original = _make_paper()
    metadata = original.model_copy(update={"html_url": ""})
    calls = []

    async def resolve(edition):
        calls.append(edition)
        return original, None

    async def fetch(url, ttl):
        calls.append(url)
        return Document(_rich_html(), time.time(), "live")

    monkeypatch.setattr(catalog_reader, "abstract_record", resolve)
    monkeypatch.setattr(catalog_reader, "fetch_document", fetch)
    result = await catalog_reader._load_reader(metadata.id, metadata)
    assert result.paper.html_url == original.html_url
    assert calls == [metadata.id, original.html_url]
    original.html_url = "https://arxiv.org/html/2410.12345v1"
    with pytest.raises(HTTPException, match="edition"):
        await catalog_reader._load_reader(metadata.id, metadata)
    assert calls[-1] == metadata.id


def test_gateway_snapshot_exposes_progress_fields_and_environment_scope(monkeypatch):
    from backend.app.core.config import get_settings
    from backend.app.retrieval.arxiv_gateway import gateway

    snap = gateway().snapshot()
    assert snap["scope"] == f"isolated {get_settings().app.environment}"
    progress = snap["local_index_progress"]
    for key in ("completed_categories", "total_categories", "missing_records", "current_pages"):
        assert key in progress


@pytest.mark.asyncio
async def test_ingest_paper_skips_verified_public_source_when_already_lexical_ready(monkeypatch):
    from backend.app import ingest
    from backend.app.core.schemas import PaperIngestRequest, ParagraphInput

    calls = 0

    async def count_verify(*args, **kwargs):
        nonlocal calls
        calls += 1
        return None

    monkeypatch.setattr(ingest, "_verified_public_source", count_verify)
    paper_req = PaperIngestRequest(
        arxiv_id="2410.12345",
        version="v1",
        title="Cached Paper",
        canonical_url="https://arxiv.org/html/2410.12345v1",
        parser_version="web-html-1.2",
        paragraphs=[ParagraphInput(id="p1", section_id="s1", section_path="1. Intro", text="Sample text")],
    )
    first = await ingest.ingest_paper(paper_req, "owner-repeat")
    assert first.lexical_ready is True and calls == 1

    second = await ingest.ingest_paper(paper_req, "owner-repeat")
    assert second.paper_id == first.paper_id
    assert second.lexical_ready is True and calls == 1
