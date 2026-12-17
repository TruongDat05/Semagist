import pytest

from backend.app.research_metadata.schemas import atom, crossref, openalex


def test_metadata_without_abstract_and_distinct_editions():
    authors = [{"author": {"display_name": str(i)}} for i in range(14)]
    oa = openalex(
        {
            "id": "https://openalex.org/W123",
            "ids": {
                "pmid": "abc",
                "doi": "https://doi.org/10.1234/X",
                "isbn": ["9780521897877", "9781139034807"],
            },
            "title": "α",
            "authorships": [*authors, {"author": {"display_name": None}}],
        }
    )
    assert len(oa.authors) == 14 and oa.record.ids["pmid"] == "abc"
    assert oa.record.ids["isbn:0"] == "9780521897877" and oa.record.ids["isbn:1"] == "9781139034807"
    journal = crossref(
        {"DOI": "10.1234/X", "title": ["α"], "abstract": "protected"}, "doi:10.1234/x"
    )
    assert journal.abstract is None and journal.version.kind == "publication"
    with pytest.raises(ValueError):
        crossref({"DOI": "10.1234/X", "title": ["a"]}, "10.1234/Y")
    papers = atom(feed("hep-th/9901001v1", "hep-th", "math.AG"))
    assert papers[0].version.external_id == "hep-th/9901001v1"
    assert not papers[0].version.html and papers[0].record.ids["doi"] == "10.1234/X"
    assert len({oa.version.id, journal.version.id, papers[0].version.id}) == 3


def feed(key, category, other="cs.AI"):
    return f"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:a="http://arxiv.org/schemas/atom">
    <entry><id>https://arxiv.org/abs/{key}</id><title>α</title>
    <category term="{category}"/><category term="{other}"/><a:doi>10.1234/X</a:doi></entry></feed>"""


def test_replay_and_mapping():
    from backend.app.core.db import get_connection, init_db
    from backend.app.research_metadata.store import register, resolve

    init_db()
    first, second = [atom(feed("hep-th/9901001v" + v, "hep-th"))[0] for v in ("1", "2")]
    assert first.work_id == second.work_id
    for item in (first, first, second):
        register(item)
    init_db()
    assert resolve("hep-th/9901001v1") == first.version.id
    assert resolve("hep-th/9901001") is None
    assert (
        get_connection().execute("select count(*) from work_versions").fetchone()[0]
        == 2
    )
    first.version.id = second.version.id
    with pytest.raises(ValueError):
        register(first)


@pytest.mark.asyncio
async def test_unknown_rights_block_even_warm_cache(monkeypatch):
    from fastapi import HTTPException

    from backend.app import catalog, catalog_reader

    async def cached(*a, **kw):
        pytest.fail("restricted data read")

    monkeypatch.setattr(catalog_reader, "_load_reader", cached)
    monkeypatch.setattr(catalog, "_fetch_document", cached)
    for op in [
        catalog_reader.get_reader("2201.12345v2"),
        catalog.fetch_document("https://arxiv.org/html/2201.12345v2"),
    ]:
        with pytest.raises(HTTPException) as denied:
            await op
        assert denied.value.status_code == 403


def client(owner="one"):
    from fastapi.testclient import TestClient

    from backend.app.main import app

    return TestClient(app, headers={"Authorization": "Bearer " + owner})


def test_stem_search(monkeypatch):
    import httpx

    from backend.app.research_metadata.schemas import GROUPS

    c = client()
    path = "/api/v1/discovery/search"
    assert c.get(path, params={"q": "math"}).status_code == 404
    monkeypatch.setenv("SEMAGIST_STEM", "true")
    assert len(GROUPS) == 8 and sum(map(len, GROUPS.values())) == 155

    def reply(request):
        assert "C++" in request.url.params["search_query"]
        body = feed("hep-th/9901001v1", code)
        return httpx.Response(
            200, text=body.replace("</feed>", body[body.index("<entry>") :])
        )

    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply)
    )
    for group in GROUPS.values():
        code = next(iter(group))
        r = c.get(path, params={"q": "C++ H₂O", "field": code})
        assert r.status_code == 200, r.text
        [item] = r.json()["items"]
        assert item["access"]["reader"]["outcome"] == "unknown"
        assert item["version"]["source_link"]["url"].endswith("hep-th/9901001v1")


def async_reply(callback):
    async def respond(self, request):
        return callback(request)

    return respond


def test_partial_graph_doi_preview_and_export(monkeypatch):
    import httpx

    for key in ("STEM", "OPENALEX", "CROSSREF"):
        monkeypatch.setenv("SEMAGIST_" + key, "true")
    monkeypatch.setenv("CROSSREF_MAILTO", "test@example.org")
    monkeypatch.setenv("OPENALEX_API_KEY", "test")
    monkeypatch.setenv("OPENALEX_DAILY_REQUESTS", "1")

    def reply(req):
        if req.url.host == "api.openalex.org":
            return httpx.Response(429)
        if req.url.host == "api.crossref.org":
            return httpx.Response(
                200, json={"message": {"title": ["α & β"], "DOI": "10.1234/x(y)"}}
            )
        return httpx.Response(200, text=feed("2501.00001v2", "math.AG"))

    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply)
    )
    c = client()
    results = c.get("/api/v1/discovery/search?q=p53&source=combined").json()
    assert results["partial"] and results["source_status"] == {
        "openalex": "rate_limited",
        "arxiv": "success",
    }
    assert len(results["items"]) == 1
    preview = c.post(
        "/api/v1/imports/doi/resolve", json={"doi": "https://doi.org/10.1234/X(Y)"}
    ).json()
    id = preview["version"]["id"]
    assert "α \\& β" in c.get(f"/api/v1/versions/{id}/export?format=bibtex").text
    assert (
        "DO  - 10.1234/x(y)" in c.get(f"/api/v1/versions/{id}/export?format=ris").text
    )


def test_library_converges_without_owner_leak(monkeypatch):
    from backend.app.research_metadata.store import register

    for flag in ("STEM", "STEM_LIBRARY"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    a, b, c = client(), client(), client("two")
    item = atom(feed("2401.00001v1", "math.AG"))[0]
    register(item)
    path = "/api/v1/library/items"
    mutation = {
        "op": "phone-1",
        "version_id": item.version.id,
        "revision": 0,
        "tags": ["α"],
    }
    one = a.post("/api/v1/library/sync", json=mutation)
    assert one.status_code == 200, one.text
    assert b.post("/api/v1/library/sync", json=mutation).json() == one.json()
    assert b.get(path).json()[0]["tags"] == ["α"] and not c.get(path).json()
    mutation.update(op="laptop-1", deleted=True)
    assert b.post("/api/v1/library/sync", json=mutation).status_code == 409
    mutation.update(revision=1)
    assert b.post("/api/v1/library/sync", json=mutation).status_code == 200
    assert a.get(path).json() == []
    assert a.get("/api/v1/library/changes?since=1").json()[0]["deleted"]


def test_restore_and_rights_revocation(monkeypatch, tmp_path):
    import hashlib
    import sqlite3

    from backend.app import catalog
    from backend.app.core.db import backup_database, get_connection, init_db
    from backend.app.research_metadata.store import register

    db = get_connection()
    key = "2401.00001v1"
    db.execute(
        "INSERT INTO reading_states VALUES('one',?,'S1',0.43,19,'before')", (key,)
    )
    db.execute(
        "INSERT INTO annotations(annotation_id,owner_id,paper_key,kind,created_at,updated_at) VALUES('A','one',?,'highlight','before','before')",
        (key,),
    )
    db.execute(
        "INSERT INTO paper_notebooks(owner_id,paper_key,created_at,updated_at) VALUES('one',?,'before','before')",
        (key,),
    )
    db.commit()

    def inventory(conn):
        return [
            hashlib.sha256(
                repr(
                    [tuple(r) for r in conn.execute("select * from " + table)]
                ).encode()
            ).hexdigest()
            for table in (
                "paper_notebooks",
                "annotations",
                "reading_states",
                "usage_ledger",
            )
        ]

    before = inventory(db)
    path = str(tmp_path / "restore.db")
    backup_database(path)
    # Rehearse the additive migrations on a restored pre-STEM fixture.
    with sqlite3.connect(path) as old:
        old.execute(
            "DELETE FROM schema_migrations WHERE name LIKE 'phase15_%' OR name LIKE 'phase16_%' OR name LIKE 'phase17_%'"
        )
        for table in (
            "reading_progress",
            "stem_quota",
            "feed_matches",
            "feed_items",
            "saved_searches",
            "library_sync_events",
            "library_items",
            "rights_observations",
            "legacy_paper_mappings",
            "source_records",
            "work_versions",
            "research_works",
        ):
            old.execute("DROP TABLE " + table)
    init_db(path)
    init_db(path)
    with sqlite3.connect(path) as restored:
        assert inventory(restored) == before
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            restored.execute(
                "SELECT count(*) FROM schema_migrations WHERE name LIKE 'phase15_%' OR name LIKE 'phase16_%' OR name LIKE 'phase17_%'"
            ).fetchone()[0]
            == 3
        )
    item = atom(
        feed(key, "cs.AI").replace(
            "</entry>", f'<link href="https://arxiv.org/html/{key}"/></entry>'
        )
    )[0]
    register(item)
    monkeypatch.setenv("SEMAGIST_STEM", "true")
    c = client()
    grant_edition(key)
    from backend.tests.test_reader_cache import _rich_html

    catalog._cache_write(item.version.html.url, _rich_html(key))
    url = f"/api/v1/versions/{item.version.id}/reader"
    doc = c.get(url)
    assert doc.status_code == 200, doc.text
    assert doc.json()["paper"]["id"] == key
    legacy = c.get("/api/v1/catalog/papers/" + key + "/reader")
    assert {"private", "no-store"} <= set(legacy.headers["cache-control"].split(", "))
    assert legacy.json()["content_html"] == doc.json()["content_html"]
    monkeypatch.setenv("SEMAGIST_STEM_OVERVIEW", "true")
    excerpts = url.replace("/reader", "/overviews?sections=true")
    result = c.post(excerpts).json()
    assert result["coverage"] == "selected_sections"
    method = result["evidence"][1]
    assert method["anchor"] == "pl-S1.p1"
    assert method["url"] == f"https://arxiv.org/html/{key}#S1.p1"
    assert method["version_id"] == item.version.id
    assert method["artifact_hash"] == hashlib.sha256(doc.json()["content_html"].encode()).hexdigest()
    assert method["span_hash"] == hashlib.sha256(method["text"].encode()).hexdigest()
    db.execute("UPDATE rights_observations SET outcome='deny' WHERE action='quote'")
    db.commit()
    assert c.post(excerpts).status_code == 403
    assert c.get(url).status_code == 200
    db.execute("UPDATE rights_observations SET outcome='deny' WHERE action='reader'")
    db.commit()
    assert c.get(url).status_code == 403
    monkeypatch.delenv("SEMAGIST_STEM")
    assert c.get("/api/v1/catalog/papers/" + key + "/reader").status_code == 403
    assert inventory(db) == before


def test_overview_source_links_and_suppression(monkeypatch):
    from backend.app.research_metadata.store import register

    for name in ("STEM", "STEM_OVERVIEW", "STEM_RESOURCES", "STEM_REVIEWS"):
        monkeypatch.setenv("SEMAGIST_" + name, "true")
    item = atom(feed("2401.00001v2", "math.AG"))[0]
    register(item)
    c = client()
    url = f"/api/v1/versions/{item.version.id}/overviews"
    assert c.post(url).json()["coverage"] == "metadata_only"
    item.abstract = "Measured −3.2 μm. https://github.com/Example/Lab https://huggingface.co/datasets/team/data https://openreview.net/forum?id=abC123 https://github.com.evil/a/b"
    register(item)
    response = c.post(url).json()
    assert response["coverage"] == "abstract_only"
    assert response["evidence"][0]["text"] == item.abstract
    path = "/api/v1/works/" + item.work_id
    links = c.get(path + "/resources").json()
    assert [link["kind"] for link in links] == ["repository", "dataset"]
    assert all(link["relationship"] == "unverified" for link in links)
    assert (
        c.get(path + "/reviews").json()[0]["url"]
        == "https://openreview.net/forum?id=abC123"
    )
    item.abstract = None
    register(item)
    assert c.get(path + "/reviews").json() == []
    assert c.post(url).json()["evidence"] == []


def test_private_feed(monkeypatch):
    import httpx

    for name in ("STEM", "STEM_FEED"):
        monkeypatch.setenv("SEMAGIST_" + name, "true")
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport,
        "handle_async_request",
        async_reply(
            lambda req: httpx.Response(200, text=feed("2401.00001v2", "math.AG"))
        ),
    )
    a, b = client(), client("two")
    path = "/api/v1/feed"
    searches = "/api/v1/saved-searches"
    assert a.get(path).json() == []
    saved = a.post(searches, json={"query": "H₂O"}).json()
    assert a.post(searches, json={"query": " H₂O "}).json() == saved
    assert a.post(path + "/refresh").status_code == 200
    assert not b.get(path).json()
    [event] = a.get(path).json()
    assert event["reason"] == "H₂O"
    assert a.post(path + "/" + event["id"] + "/dismiss").status_code == 200
    a.post(path + "/refresh")
    assert not a.get(path).json()
    assert a.delete(searches + "/" + saved["id"]).status_code == 200
    assert not a.get(searches).json()


def test_progress_conflict_and_furthest(monkeypatch):
    from backend.app.research_metadata.store import register

    for flag in ("STEM", "STEM_LIBRARY"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    item = atom(feed("hep-th/9901001v2", "hep-th"))[0]
    register(item)
    path = "/api/v1/versions/" + item.version.id + "/progress"
    a, b = client(), client("two")
    change = {
        "anchor": "S1",
        "scroll_ratio": 0.8,
        "font_size": 18,
        "base": None,
        "content_hash": "a" * 64,
    }
    first = a.put(path, json=change)
    assert first.status_code == 200
    assert b.get(path).json()["scroll_ratio"] == 0
    change["scroll_ratio"] = 0.2
    assert a.put(path, json=change).status_code == 409
    change["base"] = first.json()["updated_at"]
    assert a.put(path, json=change).json()["furthest"] == 0.8
    assert a.get(path).json()["scroll_ratio"] == 0.2
    for owner in (a, b):
        response = owner.post("/api/v1/library/sync", json={
            "op": "save", "revision": 0, "version_id": item.version.id,
        })
        assert response.status_code == 200
    assert client().get("/api/v1/library/items").json()[0]["scroll_ratio"] == 0.2
    assert b.get("/api/v1/library/items").json()[0]["scroll_ratio"] is None


def test_import_preview_replay_and_unresolved(monkeypatch):
    from backend.app.research_metadata.store import register

    for flag in ("STEM", "STEM_LIBRARY", "STEM_IMPORT"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    register(atom(feed("hep-th/9901001v1", "hep-th"))[0])
    c = client()
    path = "/api/v1/library/import"
    batch = {
        "batch": "device-1",
        "records": [
            {"key": key, "saved_at": "2026-01-01T00:00:00Z"}
            for key in ("hep-th/9901001v1", "hep-th/9901001")
        ],
    }
    preview = c.post(path + "/preview", json=batch).json()
    assert preview["states"] == ["ready", "unresolved"]
    assert c.get("/api/v1/library/items").json() == []
    body = {**batch, "digest": preview["digest"]}
    assert c.post(path, json=body).json()["states"] == ["imported", "unresolved"]
    assert c.post(path, json=body).json()["states"] == ["existing", "unresolved"]
    [item] = c.get("/api/v1/library/items").json()
    assert item["saved_at"] == "2026-01-01T00:00:00Z"
    body["records"].pop()
    assert c.post(path, json=body).status_code == 409


def test_graph_direction_budget_and_owner_cache(monkeypatch):
    import httpx

    from backend.app.core.db import get_connection

    for flag in ("STEM", "OPENALEX"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    monkeypatch.setenv("OPENALEX_API_KEY", "fixture")
    monkeypatch.setenv("OPENALEX_DAILY_REQUESTS", "3")
    filters = []

    def reply(req):
        query = req.url.params.get("filter")
        filters.append(query)
        key = {None: "W1", "openalex:W2": "W2", "cites:W1": "W3"}[query]
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "https://openalex.org/" + key,
                        "title": "同名",
                        "referenced_works": ["https://openalex.org/W2"],
                    }
                ]
            },
        )

    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply)
    )
    c = client()
    path = "/api/v1/discovery/search?source=openalex&q=test"
    work = c.get(path).json()["items"][0]
    url = "/api/v1/works/" + work["work_id"]
    for mode, expected in [("references", "W2"), ("citations", "W3")]:
        get_connection().execute("UPDATE stem_quota SET until=0")
        get_connection().commit()
        assert (
            c.get(url + "/" + mode).json()["items"][0]["version"]["external_id"]
            == expected
        )
    get_connection().execute("UPDATE stem_quota SET until=0")
    get_connection().commit()
    assert c.get(path).json()["items"] == [work]
    assert (
        client("two").get(path).json()["source_status"]["openalex"]
        == "budget_exhausted"
    )
    assert len(filters) == 3


@pytest.mark.asyncio
async def test_unknown_denies_ingest_pdf_proxy_and_vectors(tmp_path):
    from fastapi import HTTPException

    from backend.app.core.db import get_connection
    from backend.app.core.schemas import PaperIngestRequest
    from backend.app.ingest import ingest_paper
    from backend.app.retrieval.external_fulltext import fetch_arxiv_pdf_pages
    from backend.app.routes.catalog import figure_image

    req = PaperIngestRequest(
        title="No grant",
        arxiv_id="2401.12345",
        version="v1",
        canonical_url="https://arxiv.org/html/2401.12345v1",
    )
    for op in (
        lambda: ingest_paper(req, "owner"),
        lambda: figure_image(req.canonical_url + "/x.png"),
        lambda: fetch_arxiv_pdf_pages("2401.12345v1", cache_dir=tmp_path),
    ):
        with pytest.raises(HTTPException) as exc:
            await op()
        assert exc.value.status_code == 403
    for table in ("papers", "artifact_vectors", "usage_ledger", "runs"):
        assert (
            get_connection().execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
        )


@pytest.mark.asyncio
async def test_revoked_source_blocks_provider_pool(monkeypatch):
    import httpx
    from fastapi import HTTPException

    from backend.app import policy
    from backend.app.providers.client import _provider_http_client

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: pytest.fail("provider acquired")
    )
    with policy.processing():
        policy.track("2401.00001v1", "external", "embed")
        with pytest.raises(HTTPException) as denied:
            async with _provider_http_client(1):
                pytest.fail("unreachable")
        assert denied.value.status_code == 403
    policy.recheck()


def test_source_metrics_require_admin(monkeypatch):
    from backend.app.core.security import require_admin
    from backend.app.main import app

    monkeypatch.setenv("SEMAGIST_STEM", "true")
    c = client()
    path = "/api/v1/admin/operations/stem"
    assert c.get(path).status_code in (401, 403)
    monkeypatch.setitem(
        app.dependency_overrides, require_admin, lambda: {"account_id": "fixture"}
    )
    assert c.get(path).json() == {
        "sources": ["arxiv"],
        "quota": [],
        "expired_grants": 0,
    }


@pytest.mark.asyncio
async def test_reader_rejects_conflicting_metadata_before_fetch(monkeypatch):
    from fastapi import HTTPException
    from backend.app import catalog_reader
    from backend.tests.test_reader_cache import _make_paper

    key = "2401.12345v1"
    grant_edition(key)
    other = _make_paper("2401.12345v2")

    async def lookup(_):
        return other

    async def unexpected(*args, **kwargs):
        pytest.fail("fetched the wrong edition")

    monkeypatch.setattr(catalog_reader, "get_catalog_paper", lookup)
    monkeypatch.setattr(catalog_reader, "fetch_document", unexpected)
    for resolved in ("2401.12345v2", key):
        other.id = resolved
        with pytest.raises(HTTPException) as error:
            await catalog_reader.get_reader(key)
        assert error.value.status_code == 502


def grant_edition(key):
    import time
    from backend.app.core.db import transaction

    with transaction() as db:
        db.executemany(
            "INSERT INTO rights_observations VALUES(?,?,'https://example.org/license','stem-1','allow',?)",
            [
                (key, action, time.time() + 300)
                for action in ("reader", "fetch", "cache", "parse", "figure", "quote")
            ],
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["download", "parse"])
async def test_revoked_inflight_reader_does_not_populate_cache(monkeypatch, phase):
    import httpx
    from fastapi import HTTPException
    from backend.app import catalog, catalog_reader
    from backend.app.core.db import transaction
    from backend.app.research_metadata.store import register
    from backend.tests.test_reader_cache import _rich_html

    key = "2401.12345v2"
    url = f"https://arxiv.org/html/{key}"
    body = feed(key, "math.AG").replace("</entry>", f'<link href="{url}"/></entry>')
    register(atom(body)[0])
    monkeypatch.setenv("SEMAGIST_STEM", "true")
    grant_edition(key)

    def revoke(action):
        with transaction() as db:
            db.execute("UPDATE rights_observations SET outcome='deny' WHERE action=?", (action,))

    def reply(req):
        assert str(req.url) == url
        if phase == "download":
            revoke("cache")
        return httpx.Response(200, text=_rich_html(key))

    original = catalog_reader.parse_reader

    def parse(*args):
        assert phase == "parse"
        revoke("parse")
        return original(*args)

    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply)
    )
    monkeypatch.setattr(catalog_reader, "parse_reader", parse)
    with pytest.raises(HTTPException) as error:
        await catalog_reader.get_reader(key)
    assert error.value.status_code == 403
    if phase == "download":
        assert catalog._cache_read(url) is None
    with catalog_reader.gateway().db() as db:
        assert not db.execute("SELECT 1 FROM reader_docs").fetchone()
    assert not len(catalog_reader._reader_cache)


@pytest.mark.asyncio
@pytest.mark.parametrize("redirect", [False, True])
async def test_figure_stays_on_permitted_edition(monkeypatch, redirect):
    import httpx
    from fastapi import HTTPException

    from backend.app.core.db import transaction
    from backend.app.routes.catalog import figure_image

    url = "https://arxiv.org/html/2401.12345v1/plot.png"
    grant_edition("2401.12345v1")
    grant_edition("2401.12345v2")

    def reply(req):
        assert str(req.url) == url
        if redirect:
            return httpx.Response(302, headers={"location": url.replace("v1", "v2")})
        with transaction() as db:
            db.execute("UPDATE rights_observations SET outcome='deny' WHERE action='figure'")
        return httpx.Response(200, content=b"fixture", headers={"content-type": "image/png"})

    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply)
    )
    with pytest.raises(HTTPException) as error:
        await figure_image(url)
    assert error.value.status_code == 403


def test_overview_uses_edition_url_for_generated_anchors():
    import time
    from backend.app.catalog_reader import parse_reader
    from backend.app.research_metadata.evidence import overview
    from backend.tests.test_reader_cache import _make_paper

    paper = _make_paper()
    body = feed(paper.id, "math.AG").replace(
        "</entry>", f'<link href="{paper.html_url}"/></entry>'
    )
    doc = parse_reader(
        paper,
        '<article class="ltx_document"><p>Paragraph without a source ID.</p></article>',
        time.time(),
        "live",
    )
    [excerpt] = overview(atom(body)[0], doc)["evidence"]
    assert excerpt["url"] == paper.html_url
    assert excerpt["anchor"] == "pl-paragraph-0"


@pytest.mark.asyncio
async def test_persisted_reader_with_wrong_edition_is_reparsed(monkeypatch):
    import time

    from backend.app import catalog, catalog_reader
    from backend.app.research_metadata.store import register
    from backend.tests.test_reader_cache import _make_paper, _rich_html

    key = "2401.12345v2"
    url = f"https://arxiv.org/html/{key}"
    body = feed(key, "math.AG").replace("</entry>", f'<link href="{url}"/></entry>')
    register(atom(body)[0])
    monkeypatch.setenv("SEMAGIST_STEM", "true")
    grant_edition(key)
    catalog._cache_write(url, _rich_html(key, "current"))
    stale = catalog_reader.parse_reader(
        _make_paper("2401.12345v1", "α"),
        _rich_html("2401.12345v1", "previous"),
        time.time(),
        "cached",
    )
    monkeypatch.setattr(
        catalog_reader.gateway(), "cached_reader", lambda _: stale.model_dump_json()
    )
    result = await catalog_reader.get_reader(key)
    assert result.ingest.version == "v2"
    assert "current" in result.content_html and "previous" not in result.content_html


@pytest.mark.parametrize("environment", ["development", "beta"])
def test_cc_reader_checks_exact_edition_without_persistent_grants(monkeypatch, environment):
    import httpx

    from backend.app import policy
    from backend.app.core.config import get_settings
    from backend.app.core.db import get_connection
    from backend.tests.test_reader_cache import _rich_html

    monkeypatch.setenv("APP_ENVIRONMENT", "development")
    monkeypatch.setenv("SEMAGIST_STEM_CC_READER", "true")
    get_settings.cache_clear()
    # Keep the isolated test app and exercise only the policy environment.
    from types import SimpleNamespace
    from backend.app.policy import arxiv
    monkeypatch.setattr(arxiv, "get_settings", lambda: SimpleNamespace(app=SimpleNamespace(environment=environment)))
    urls = []
    key = "2501.00663v1"

    def reply(req):
        urls.append(req.url.path)
        if req.url.path.startswith("/abs/"):
            paper = req.url.path[5:]
            license = "by" if paper == key else "by-nc"
            return httpx.Response(200, text=f"""
            <meta name="citation_arxiv_id" content="2501.00663">
            <meta name="citation_title" content="A real title">
            <meta name="citation_date" content="2025/01/01">
            <meta name="citation_author" content="Test Author">
            <div class="subjects">Algebraic Geometry (math.AG)</div>
            <blockquote class="abstract">Abstract</blockquote>
            <div class="submission-history">[v1] Wed, 1 Jan 2025 12:30:00 UTC
            [v2] Thu, 2 Jan 2025 12:30:00 UTC</div>
            <a href="/html/{paper}">HTML</a>
            <div class="abs-license"><a href="http://creativecommons.org/licenses/{license}/4.0/">license</a></div>""")
        assert req.url.path == "/html/" + key
        return httpx.Response(200, text=_rich_html(key))

    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply)
    )
    c = client()
    path = "/api/v1/catalog/papers/" + key + "/reader"
    for _ in range(2):
        r = c.get(path)
        assert r.status_code == 200, r.text
        assert r.json()["license_url"] == "https://creativecommons.org/licenses/by/4.0/"
    assert not policy.allowed(key, "fetch")
    assert not policy.allowed(key, "ai")
    assert c.get(path.replace(key, "2501.00663v2")).status_code == 403
    assert urls == ["/abs/" + key, "/html/" + key, "/abs/2501.00663v2"]
    db = get_connection()
    assert db.execute("SELECT COUNT(*) FROM rights_observations").fetchone()[0] == 0
    grant_edition(key)
    db.execute("UPDATE rights_observations SET outcome='deny' WHERE action='reader'")
    db.commit()
    assert c.get(path).status_code == 403


def test_main_catalog_stem_filters_cache_and_bound_cursor(monkeypatch):
    import httpx

    monkeypatch.setenv("SEMAGIST_STEM", "true")
    calls = []

    def reply(req):
        params = req.url.params
        calls.append(params)
        body = feed("hep-th/9901001v1", "hep-th", "math.AG")
        return httpx.Response(200, text=body.replace(
            "<entry>", "<entry><published>1999-01-02T12:00:00Z</published>"
        ))

    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply)
    )
    c = client()
    base = "/api/v1/catalog/"
    assert len(c.get(base + "fields?stem=true").json()["fields"]) == 155
    params = dict(stem=True, fields="hep-th,math.AG", page_size=1, date_from="1999-01-01",
                  date_to="1999-01-03", sort="oldest", q="C++")
    path = base + "papers"
    page = c.get(path, params=params).json()
    assert page["papers"][0]["html_url"] == ""
    assert page["next_cursor"]
    assert "cat:hep-th OR cat:math.AG" in calls[0]["search_query"]
    assert "submittedDate:[199901010000 TO 199901032359]" in calls[0]["search_query"]
    assert calls[0]["sortOrder"] == "ascending"
    hit = c.get(path, params=params).json()
    assert hit["cache_status"] == "cached" and hit["fetched_at"] == page["fetched_at"]
    assert len(calls) == 1
    params["cursor"] = page["next_cursor"]
    assert client("another").get(path, params=params).status_code == 422
    assert c.get(path, params=params | {"sort": "newest"}).status_code == 422
    assert c.get(path, params=params).status_code == 200
    assert calls[-1]["start"] == "1"
    assert c.get(base + "papers/hep-th/9901001v1").json()["id"] == "hep-th/9901001v1"


def test_abstract_ai_exact_offsets_owner_and_source_invalidation(monkeypatch):
    import json

    from backend.app.core.db import get_connection
    from backend.app.providers.client import LLMClient
    from backend.app.research_metadata.store import register

    for flag in ("STEM", "STEM_OVERVIEW"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    item = atom(feed("2401.00001v2", "math.AG"))[0]
    register(item)
    path = f"/api/v1/versions/{item.version.id}/abstract-overview"
    c = client()
    assert c.post(path).status_code == 404
    monkeypatch.setenv("SEMAGIST_STEM_OVERVIEW_AI", "true")
    assert c.post(path).status_code == 422
    item.abstract = "We present a sensor. It measured −3.2 μm."
    register(item)
    calls = []

    async def select(self, **kwargs):
        calls.append(json.loads(kwargs["messages"][1]["content"]))
        return {"text": json.dumps(dict(contribution=1, findings=2, method=None, limitations=None))}

    monkeypatch.setattr(LLMClient, "stream_markdown", select)
    result = c.post(path).json()
    assert result["missing"] == ["method", "limitations"]
    finding = result["evidence"]["findings"]
    assert finding["text"] == item.abstract[finding["start"]:finding["end"]] == "It measured −3.2 μm."
    assert c.post(path).json()["cached"] and len(calls) == 1
    assert client("second").post(path).status_code == 429
    db = get_connection()
    db.execute("UPDATE stem_quota SET until=0 WHERE source='abstract-overview'")
    db.commit()
    assert not client("second").post(path).json()["cached"]
    item.abstract = "We present a sensor."
    register(item)
    db.execute("UPDATE stem_quota SET until=0 WHERE source='abstract-overview'")
    db.commit()
    assert c.post(path).status_code == 502
    assert calls[-1] == {"1": item.abstract}
    assert c.post(path).status_code == 429


def test_compound_intro_query(monkeypatch):
    import httpx

    monkeypatch.setenv("SEMAGIST_STEM", "true")

    def reply(req):
        query = req.url.params["search_query"]
        assert query.startswith('ti:"quantum computing" AND (ti:survey OR ti:introduction')
        return httpx.Response(200, text=feed("2401.12345v1", "quant-ph"))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    result = client().get("/api/v1/catalog/papers?stem=true&intro=true&q=quantum+computing+survey+introduction")
    assert result.status_code == 200


def test_link_preview_only_for_current_public_resources(monkeypatch):
    import httpx
    from backend.app.research_metadata.store import register

    monkeypatch.setenv("SEMAGIST_STEM", "true")
    monkeypatch.setenv("SEMAGIST_STEM_RESOURCES", "true")
    item = atom(feed("9912.99999v1", "math.AG"))[0]
    git = "https://github.com/team/code"
    hf = "https://huggingface.co/datasets/team/data"
    item.abstract = f"Resources {git} {hf}."
    register(item)
    path = f"/api/v1/versions/{item.version.id}/link-preview"
    calls = []

    def reply(req):
        calls.append(str(req.url))
        if req.url.host == "api.github.com":
            return httpx.Response(200, json={"private": True, "full_name": "team/code"})
        return httpx.Response(200, json={
            "id": "team/data", "private": False, "gated": "manual",
            "sha": "abcdef", "cardData": {"license": "cc-by-4.0"},
        })

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    c = client()
    assert c.post(path, json={"url": git + "-other"}).status_code == 404
    assert c.post(path, json={"url": git}).status_code == 404
    data = c.post(path, json={"url": hf}).json()
    assert (data["access"], data["license"], data["revision"]) == ("gated", "cc-by-4.0", "abcdef")
    item.abstract = None
    register(item)
    assert c.post(path, json={"url": hf}).status_code == 404
    assert calls == ["https://api.github.com/repos/team/code", "https://huggingface.co/api/datasets/team/data"]


def test_openreview_public_notes_preserve_opposing_ratings_and_omit_restricted(monkeypatch):
    import httpx
    from backend.app.research_metadata.store import register

    monkeypatch.setenv("SEMAGIST_STEM", "true")
    monkeypatch.setenv("SEMAGIST_STEM_REVIEWS", "true")
    item = atom(feed("9912.99999v1", "math.AG"))[0]
    url = "https://openreview.net/forum?id=abc"
    item.abstract = url
    register(item)
    path = f"/api/v1/versions/{item.version.id}/link-preview"
    public = dict(forum="abc", readers=["everyone"])
    venue = "ICLR.cc/2025/Conference"
    prefix = venue + "/Submission12/"
    submission = dict(public, id="abc", number=12, content={"venueid": {"value": venue}})
    def note(key, invitation, **fields):
        return dict(public, id=key, replyto="abc", invitations=[prefix + "-/" + invitation],
                    content={k: {"value": v} for k, v in fields.items()})

    review = note("A", "Official_Review", rating="2: reject", strengths="private")
    review["content"]["strengths"]["readers"] = ["user"]
    review["license"] = "CC BY 4.0"
    notes = [
        submission, review,
        note("B", "Official_Review", rating="8: accept"),
        note("C", "Decision", decision="Accept") | {"readers": ["chair"]},
        note("D", "Decision", decision="Withdrawn") | {"ddate": 1},
        note("E", "Rebuttal", rebuttal="See Table 1") | {
            "signatures": [prefix + "Authors"], "replyto": "A", "license": "CC BY 4.0"},
        note("F", "Decision", decision="Reject"),
        note("G", "Rebuttal", rebuttal="not an author"),
    ]

    def reply(req):
        assert req.url.host == "api2.openreview.net" and req.url.params["forum"] == "abc"
        return httpx.Response(200, json={"notes": notes, "count": len(notes)})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    response = client().post(path, json={"url": url, "forum": True}).json()
    assert [n["fields"] for n in response["notes"]] == [
        {"rating": "2: reject"}, {"rating": "8: accept"},
        {"rebuttal": "See Table 1"}, {"decision": "Reject"},
    ]
    assert response["notes"][2]["parent"] == "A"
    assert response["notes"][3]["url"] == url + "&noteId=F"


def test_stem_direct_link_without_previous_search(monkeypatch):
    import httpx

    monkeypatch.setenv("SEMAGIST_STEM", "true")
    calls = []
    def reply(req):
        calls.append(req.url.params["id_list"])
        return httpx.Response(200, text=feed("hep-th/9901001v1", "hep-th", "math.AG"))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    c = client()
    for _ in range(2):
        direct = c.get("/api/v1/catalog/papers/hep-th%2F9901001v1")
        assert direct.status_code == 200 and direct.json()["html_url"] == ""
    assert calls == ["hep-th/9901001v1"]


def test_workspace_access_permits_arxiv_html_ai_and_honors_denial_and_no_html(monkeypatch):
    import httpx
    from backend.app import policy
    from backend.app.core.db import transaction
    from backend.app.research_metadata.store import register
    from backend.tests.test_reader_cache import _rich_html

    for flag in ("STEM", "STEM_OVERVIEW"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    monkeypatch.setenv("SEMAGIST_ARXIV_WORKSPACE_ACCESS", "true")

    html_key = "2501.12345v1"
    no_html_key = "hep-th/9711200v3"
    html_item = atom(feed(html_key, "cs.LG").replace("</entry>", "<summary>Abstract text.</summary></entry>"))[0]
    no_html_item = atom(feed(no_html_key, "hep-th").replace("</entry>", "<summary>Old abstract.</summary></entry>"))[0]
    register(html_item)
    register(no_html_item)

    def reply(req):
        if req.url.path == "/abs/" + html_key:
            return httpx.Response(200, text=f"""
            <meta name="citation_arxiv_id" content="2501.12345">
            <meta name="citation_title" content="Workspace HTML Paper">
            <meta name="citation_date" content="2025/01/01">
            <meta name="citation_author" content="Ada Lovelace">
            <div class="subjects">Machine Learning (cs.LG)</div>
            <blockquote class="abstract">Abstract text.</blockquote>
            <div class="submission-history">[v1] Wed, 1 Jan 2025 12:30:00 UTC</div>
            <a href="/html/{html_key}">HTML</a>
            <div class="abs-license"><a href="http://arxiv.org/licenses/nonexclusive-distrib/1.0/">license</a></div>""")
        if req.url.path == "/abs/" + no_html_key:
            return httpx.Response(200, text="""
            <meta name="citation_arxiv_id" content="hep-th/9711200">
            <meta name="citation_title" content="Classic Paper">
            <meta name="citation_date" content="1997/11/27">
            <meta name="citation_author" content="Juan Maldacena">
            <div class="subjects">High Energy Physics - Theory (hep-th)</div>
            <blockquote class="abstract">Old abstract.</blockquote>
            <div class="submission-history">[v1] Thu, 27 Nov 1997 12:00:00 UTC
            [v3] Thu, 22 Jan 1998 12:00:00 UTC</div>
            <div class="abs-license"><a href="http://arxiv.org/licenses/assumed-1991-2003/">license</a></div>""")
        if req.url.path == "/html/" + html_key:
            return httpx.Response(200, text=_rich_html(html_key))
        raise AssertionError(f"Unexpected URL: {req.url}")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    c = client()

    # Standard arXiv nonexclusive-distrib HTML paper opens with AI enabled.
    res = c.get(f"/api/v1/catalog/papers/{html_key}/reader")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ai_allowed"] is True
    assert body["license_url"] == "https://arxiv.org/licenses/nonexclusive-distrib/1.0/"
    assert policy.allowed(html_key, "fetch", "figure", "index", "ai", "external", "quote", "embed")

    # Section excerpts work even when registered Atom item had html=None.
    ex = c.post(f"/api/v1/versions/{html_item.version.id}/overviews?sections=true")
    assert ex.status_code == 200, ex.text
    assert ex.json()["coverage"] == "selected_sections"
    assert ex.json()["evidence"][0]["url"].startswith(f"https://arxiv.org/html/{html_key}")

    # Paper without HTML returns truthful 404 html_unavailable (not 403 permission error).
    missing = c.get("/api/v1/catalog/papers/hep-th%2F9711200v3/reader")
    assert missing.status_code == 404 and missing.json()["detail"] == "html_unavailable"
    fallback_ex = c.post(f"/api/v1/versions/{no_html_item.version.id}/overviews?sections=true")
    assert fallback_ex.status_code == 200 and fallback_ex.json()["coverage"] == "abstract_only"

    # Explicit operator denial STILL wins over workspace access.
    with transaction() as db:
        db.execute(
            "INSERT INTO rights_observations VALUES(?, 'reader', 'https://example.org/revoke', 'stem-1', 'deny', ?)",
            (html_key, 4102444800.0),
        )
    assert c.get(f"/api/v1/catalog/papers/{html_key}/reader").status_code == 403


def test_combined_rrf_deduplicates_strong_doi_and_enriches_citations(monkeypatch):
    import httpx

    for flag in ("STEM", "OPENALEX"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    monkeypatch.setenv("OPENALEX_API_KEY", "fixture")
    monkeypatch.setenv("OPENALEX_DAILY_REQUESTS", "5")

    def reply(req):
        if req.url.host == "api.openalex.org":
            return httpx.Response(200, json={
                "results": [
                    {
                        "id": "https://openalex.org/W999",
                        "ids": {"doi": "https://doi.org/10.1234/X"},
                        "title": "Shared Work",
                        "cited_by_count": 42,
                        "updated_date": "2026-12-01",
                    },
                    {
                        "id": "https://openalex.org/W888",
                        "ids": {},
                        "title": "OpenAlex Unique",
                        "cited_by_count": 7,
                    },
                ]
            })
        return httpx.Response(200, text=feed("2501.00001v1", "math.AG"))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    data = client().get("/api/v1/discovery/search?q=shared&source=combined").json()
    assert not data["partial"]
    assert len(data["items"]) == 2
    arxiv_item = next(i for i in data["items"] if i["record"]["source"] == "arxiv")
    assert arxiv_item["cited_by_count"] == 42


def test_403_preview_does_not_lock_provider_for_24h(monkeypatch):
    import httpx
    from backend.app.research_metadata.store import register

    monkeypatch.setenv("SEMAGIST_STEM", "true")
    monkeypatch.setenv("SEMAGIST_STEM_RESOURCES", "true")
    item = atom(feed("2501.00099v1", "cs.LG"))[0]
    first_url = "https://github.com/org/private-repo"
    second_url = "https://github.com/org/public-repo"
    item.abstract = f"Code: {first_url} and {second_url}."
    register(item)

    def reply(req):
        if "private-repo" in str(req.url):
            return httpx.Response(403, json={"message": "Forbidden"})
        return httpx.Response(200, json={"full_name": "org/public-repo", "private": False, "fork": False})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    c = client()
    path = f"/api/v1/versions/{item.version.id}/link-preview"
    assert c.post(path, json={"url": first_url}).status_code == 403
    from backend.app.core.db import get_connection
    row = get_connection().execute("SELECT until FROM stem_quota WHERE source='github'").fetchone()
    import time
    assert row["until"] < time.time() + 10
    get_connection().execute("UPDATE stem_quota SET until=0 WHERE source='github'")
    get_connection().commit()
    ok = c.post(path, json={"url": second_url})
    assert ok.status_code == 200 and ok.json()["name"] == "org/public-repo"


def test_abstract_overview_handles_think_tags_abbreviations_and_bibtex_eprint(monkeypatch):
    from backend.app.providers.client import LLMClient
    from backend.app.research_metadata.store import register

    for flag in ("STEM", "STEM_OVERVIEW", "STEM_OVERVIEW_AI"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    item = atom(feed("2501.00055v1", "cs.LG"))[0]
    item.abstract = "We introduce X (see Fig. 1 for layout). It reaches 98.4% accuracy on Benchmark Z."
    register(item)

    async def noisy_reply(self, **kwargs):
        return {
            "text": '<think>Analyzing...</think>\n```json\n{"contribution": 1, "method": null, "findings": 2, "limitations": null}\n```'
        }

    monkeypatch.setattr(LLMClient, "stream_markdown", noisy_reply)
    c = client()
    res = c.post(f"/api/v1/versions/{item.version.id}/abstract-overview")
    assert res.status_code == 200, res.text
    ev = res.json()["evidence"]
    assert ev["contribution"]["text"] == "We introduce X (see Fig. 1 for layout)."
    assert ev["findings"]["text"] == "It reaches 98.4% accuracy on Benchmark Z."

    bib = c.get(f"/api/v1/versions/{item.version.id}/export?format=bibtex").text
    assert "eprint = {2501.00055v1}" in bib
    assert "archivePrefix = {arXiv}" in bib
    assert "primaryClass = {cs.LG}" in bib


def test_arxiv_title_phrase_first_and_exact_ranking(monkeypatch):
    import httpx

    monkeypatch.setenv("SEMAGIST_STEM", "true")
    queries = []
    xml = """<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>https://arxiv.org/abs/2501.06425v7</id><title>Tensor Product Attention Is All You Need</title><category term="cs.CL"/></entry>
      <entry><id>https://arxiv.org/abs/1706.03762v7</id><title>Attention Is All You Need</title><category term="cs.CL"/></entry>
      <entry><id>https://arxiv.org/abs/2104.04692v3</id><title>Not All Attention Is All You Need</title><category term="cs.LG"/></entry>
    </feed>"""

    def reply(req):
        queries.append(req.url.params.get("search_query", ""))
        return httpx.Response(200, text=xml)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    c = client()
    res = c.get("/api/v1/discovery/search", params={"q": "attention is all you need", "source": "arxiv"})
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    assert items[0]["version"]["external_id"] == "1706.03762v7"
    assert items[0]["title"] == "Attention Is All You Need"
    # Single fast title-phrase request found exact match; no slow second all: fallback needed.
    assert queries == ['ti:"attention is all you need"']


def test_overview_fallback_and_lenient_json(monkeypatch):
    from backend.app.core.config import get_settings
    from backend.app.providers.client import LLMClient, StagePayloadError
    from backend.app.research_metadata.store import register

    for flag in ("STEM", "STEM_OVERVIEW", "STEM_OVERVIEW_AI"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    monkeypatch.setenv("DEEP_CHAT_MODEL", "broken-deep")
    get_settings.cache_clear()
    fallback_model = get_settings().models.generator_for(deep_research=False)
    assert fallback_model != "broken-deep"
    item = atom(feed("2501.00077v1", "cs.CL"))[0]
    item.abstract = "We introduce Transformer. Experiments evaluate machine translation. It achieves 28.4 BLEU."
    register(item)

    attempted = []

    async def scripted_reply(self, **kwargs):
        model = kwargs["model"]
        attempted.append(model)
        if model == "broken-deep":
            raise StagePayloadError("upstream model unavailable")
        # Omitted null keys + string-encoded sentence index
        return {"text": '{"contribution": "1", "findings": 3}'}

    monkeypatch.setattr(LLMClient, "stream_markdown", scripted_reply)
    c = client()
    res = c.post(f"/api/v1/versions/{item.version.id}/abstract-overview")
    assert res.status_code == 200, res.text
    assert attempted == ["broken-deep", fallback_model]
    ev = res.json()["evidence"]
    assert ev["contribution"]["text"] == "We introduce Transformer."
    assert ev["findings"]["text"] == "It achieves 28.4 BLEU."
    assert "method" not in ev and "limitations" not in ev


def test_resources_discover_public_hf_and_github(monkeypatch):
    import httpx
    from backend.app.research_metadata.store import register

    monkeypatch.setenv("SEMAGIST_STEM", "true")
    monkeypatch.setenv("SEMAGIST_STEM_RESOURCES", "true")
    item = atom(feed("1706.03762v7", "cs.CL"))[0]
    item.abstract = "Pure abstract with no embedded URLs."
    register(item)

    def reply(req):
        url = str(req.url)
        if "huggingface.co/api/models" in url:
            return httpx.Response(200, json=[
                {"id": "org/transformer-base", "private": False, "gated": False, "downloads": 42000, "tags": ["license:apache-2.0"], "lastModified": "2026-01-10T00:00:00Z"},
                {"id": "org/secret-model", "private": True},
            ])
        if "huggingface.co/api/datasets" in url:
            return httpx.Response(200, json=[
                {"id": "org/wmt14-clean", "private": False, "gated": "auto", "downloads": 9500, "tags": ["license:mit"]},
            ])
        if "api.github.com/search/repositories" in url:
            return httpx.Response(200, json={"items": [
                {"full_name": "dev/transformer-jax", "html_url": "https://github.com/dev/transformer-jax", "private": False, "disabled": False, "fork": False, "stargazers_count": 120, "license": {"spdx_id": "MIT"}, "updated_at": "2026-02-01T00:00:00Z"},
                {"full_name": "dev/private-impl", "html_url": "https://github.com/dev/private-impl", "private": True},
            ]})
        return httpx.Response(404)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    c = client()
    # Default discover=false stays strictly abstract-only (empty here)
    assert c.get(f"/api/v1/works/{item.work_id}/resources").json() == []
    # discover=true returns public GitHub + HF assets with truthful provenance
    discovered = c.get(f"/api/v1/works/{item.work_id}/resources?discover=true").json()
    urls = {r["url"]: r for r in discovered}
    assert "https://github.com/dev/transformer-jax" in urls
    assert urls["https://github.com/dev/transformer-jax"]["relationship"] == "arxiv_mention"
    assert urls["https://github.com/dev/transformer-jax"]["stars"] == 120
    assert "https://huggingface.co/org/transformer-base" in urls
    assert urls["https://huggingface.co/org/transformer-base"]["relationship"] == "arxiv_tag"
    assert urls["https://huggingface.co/datasets/org/wmt14-clean"]["access"] == "gated"
    assert "https://github.com/dev/private-impl" not in urls
    assert "https://huggingface.co/org/secret-model" not in urls


def test_feed_category_code_subscription_queries_exact_field(monkeypatch):
    import httpx

    for flag in ("STEM", "STEM_FEED"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    seen_queries = []

    def reply(req):
        seen_queries.append(req.url.params.get("search_query", ""))
        return httpx.Response(200, text=feed("2601.11111v1", "quant-ph"))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply(reply))
    c = client()
    assert c.post("/api/v1/saved-searches", json={"query": "quant-ph"}).status_code == 200
    ref = c.post("/api/v1/feed/refresh")
    assert ref.status_code == 200
    assert any("cat:quant-ph" in q for q in seen_queries)
    events = c.get("/api/v1/feed").json()
    assert len(events) == 1 and events[0]["reason"] == "quant-ph"


@pytest.mark.parametrize("environment,enabled", [("beta", True), ("production", False)])
def test_public_stem_metadata_and_overview_opt_in(monkeypatch, environment, enabled):
    from types import SimpleNamespace
    from backend.app.research_metadata import overview, sources
    for module in (overview, sources):
        monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(app=SimpleNamespace(environment=environment)))
    for key in ("OPENALEX_API_KEY", "CROSSREF_MAILTO"):
        monkeypatch.delenv(key, raising=False)
    for flag in ("OPENALEX", "CROSSREF", "STEM_OVERVIEW", "STEM_OVERVIEW_AI"):
        monkeypatch.setenv("SEMAGIST_" + flag, "true")
    monkeypatch.setenv("OPENALEX_DAILY_REQUESTS", "100")
    assert sources.providers() == (["arxiv", "openalex", "crossref"] if enabled else ["arxiv"])
    assert overview.available() is enabled
