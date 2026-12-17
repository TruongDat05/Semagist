"""Discovery provenance, pagination, and untrusted HTML boundaries, offline."""

from datetime import date
import json
import time

from bs4 import BeautifulSoup
from fastapi import HTTPException
from fastapi.testclient import TestClient
import httpx
import pytest

from backend.app import catalog
from backend.app.catalog import CatalogPaper, Document
from backend.app.catalog_reader import parse_reader
from backend.app.main import app


def abstract_page(pid, submitted, updated=None):
    base=pid.split('v')[0]
    return f'''<meta name="citation_arxiv_id" content="{base}"><meta name="citation_title" content="Verified graph research">
    <meta name="citation_date" content="2024/10/09"><meta name="citation_author" content="A">
    <blockquote class="abstract">Abstract: Graph research.</blockquote><div class="subjects">Artificial Intelligence (cs.AI)</div>
    <div class="submission-history">[v1] {submitted} UTC {('[v3] '+updated+' UTC') if updated else ''}</div>
    <a href="/html/{pid}">HTML</a>'''


@pytest.mark.asyncio
async def test_html_recovery_orders_original_timestamps_not_latest_revisions(monkeypatch):
    async def fetch(url,params=None,ttl=900):
        if '/search/' in url:
            return Document('<h1>Showing 1–2 of 2 results</h1><li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12345">old revised</a></p></li><li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12346">new</a></p></li>',time.time(),'live')
        if '12345' in url:return Document(abstract_page('2410.12345v3','Thu, 10 Oct 2024 15:00:00','Fri, 11 Oct 2024 18:00:00'),time.time(),'live')
        return Document(abstract_page('2410.12346v1','Thu, 10 Oct 2024 16:00:00'),time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    state={'s':0,'lo':'2024-10-10','hi':'2024-10-10','html_day':'2024-10-10'}
    papers,total,scanned,docs=await catalog.official_search_page('graph',['cs.AI'],'newest',state,1)
    assert papers[0].id=='2410.12346v1'
    assert papers[0].published=='2024-10-10T16:00:00Z'
    state['s']=1
    second,_,_,_=await catalog.official_search_page('graph',['cs.AI'],'newest',state,1)
    assert second[0].id=='2410.12345v3' and second[0].updated=='2024-10-11T18:00:00Z'


@pytest.mark.asyncio
async def test_abstract_recovery_preserves_utc_date_across_eastern_midnight(monkeypatch):
    async def fetch(*args,**kwargs):return Document(abstract_page('2410.12345v1','Thu, 10 Oct 2024 01:00:00'),time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    result,_=await catalog.abstract_record('2410.12345')
    assert result.published=='2024-10-10T01:00:00Z'


@pytest.mark.asyncio
async def test_atom_cursor_never_switches_to_incompatible_html_offsets_on_outage(monkeypatch):
    async def unavailable(*args,**kwargs):raise HTTPException(503,'Upstream outage')
    async def forbidden(*args,**kwargs):pytest.fail('Atom cursor offsets must not become HTML offsets')
    monkeypatch.setattr(catalog,'fetch_document',unavailable)
    monkeypatch.setattr(catalog,'official_search_page',forbidden)
    q='graph';fields=['cs.AI'];sort='newest'
    signature=catalog.hashlib.sha256(json.dumps([q,fields,sort,'None','None']).encode()).hexdigest()[:24]
    cursor=catalog.encode_cursor({'v':1,'h':signature,'s':12,'lo':'1991-01-01','hi':'2024-10-10'})
    with pytest.raises(HTTPException) as error:
        await catalog.discover(q,fields,sort,None,None,cursor,12)
    assert error.value.status_code==503


def feed(entries, total=4):
    parts = []
    for pid, category, published in entries:
        parts.append(f'''<entry><id>http://arxiv.org/abs/{pid}</id><title> A real title </title>
        <summary>Source abstract about research.</summary><published>{published}</published>
        <updated>{published}</updated><author><name>Author A</name></author>
        <category term="{category}"/><arxiv:primary_category term="{category}"/></entry>''')
    return f'''<feed xmlns="http://www.w3.org/2005/Atom"
    xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
    <opensearch:totalResults>{total}</opensearch:totalResults>{''.join(parts)}</feed>'''


def paper():
    return CatalogPaper(id="2410.12345v2", title="Research", authors=["A"], abstract="Abstract",
                        published="2024-10-10T00:00:00Z", categories=["cs.AI"], primary_category="cs.AI",
                        html_url="https://arxiv.org/html/2410.12345v2", abstract_url="https://arxiv.org/abs/2410.12345v2")


def test_categories_and_bad_inputs_do_not_contact_upstream():
    with TestClient(app) as client:
        response = client.get("/api/v1/catalog/fields")
        assert response.status_code == 200
        ids = {field["id"] for field in response.json()["fields"]}
        assert len(ids) == 41 and {"cs.AI", "cs.LG", "cs.CV", "stat.ML"} <= ids
        for params in [{"fields": "hep-th"}, {"sort": "impact"}, {"page_size": 50},
                       {"date_from": "2026-03-10", "date_to": "2026-01-01"}, {"cursor": "not-a-cursor"}]:
            assert client.get("/api/v1/catalog/papers", params=params).status_code == 422
        assert client.get("/api/v1/catalog/papers/https://evil.example/reader").status_code == 422


def test_query_scope_and_syntax_are_owned_by_server():
    query = catalog.search_query('RAG OR cat:hep-th "vision"', ["cs.AI", "cs.CV"], "2024-01-01", "2026-11-29")
    assert query.startswith("(cat:cs.AI OR cat:cs.CV) AND submittedDate:[202401010000 TO 202611292359]")
    assert 'all:"OR"' in query and 'all:"hep-th"' in query
    assert " OR cat:hep-th" not in query


def test_identifier_search_accepts_arxiv_ids_and_official_links_only():
    assert catalog.identifier_query("arXiv:2410.12345v2") == "2410.12345v2"
    assert catalog.identifier_query("https://arxiv.org/html/2410.12345v2#S1") == "2410.12345v2"
    assert catalog.identifier_query("cs/9901001") == "cs/9901001"
    assert catalog.identifier_query("https://arxiv.org/pdf/2410.12345v2.pdf?download=1") == "2410.12345v2"
    assert catalog.identifier_query("https://www.arxiv.org/abs/2410.12345v2") == "2410.12345v2"
    assert catalog.identifier_query("https://arxiv.org.evil.example/html/2410.12345") is None
    assert catalog.identifier_query("machine learning") is None


@pytest.mark.asyncio
async def test_explicit_old_version_search_does_not_inherit_latest_listing_negative(monkeypatch):
    calls = []
    async def fetch(url,params=None,ttl=900):
        calls.append(url)
        if 'api/query' in url:
            return Document(feed([('2410.12345v1','cs.AI','2024-10-10T00:00:00Z')],1),time.time(),'live')
        assert '/abs/2410.12345v1' in url
        return Document('<meta name="citation_arxiv_id" content="2410.12345"><a href="/html/2410.12345v1">HTML</a>',time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    first = await catalog.discover('2410.12345v1',[],'newest',None,None,None,12)
    assert first.papers[0].html_url.endswith('v1')
    calls.clear()
    second = await catalog.discover('https://arxiv.org/pdf/2410.12345v1.pdf',[],'newest',None,None,None,12)
    assert second.papers[0].id=='2410.12345v1'
    assert len(calls)==1 and 'api/query' in calls[0]  # Reuses the exact-version HTML proof.


def test_atom_parser_rejects_error_entries_and_non_cs():
    body = feed([("2410.12345v2", "cs.LG", "2024-10-10T00:00:00Z"),
                 ("2410.54321v1", "hep-th", "2024-10-09T00:00:00Z")])
    papers, total = catalog.parse_atom(body)
    assert len(papers) == 1 and total == 4
    assert papers[0].html_url == ""  # No constructed /html/ URL can prove availability.
    with pytest.raises(HTTPException):
        catalog.parse_atom(feed([("http://arxiv.org/api/errors#incorrect_id_format", "cs.AI", "")]))
    with pytest.raises(HTTPException):
        catalog.parse_atom("<html>Gateway challenge</html>")


@pytest.mark.parametrize("href", ["https://arxiv.org.evil.example/html/2410.12345v2",
                                 "https://arxiv.org/html/2410.54321v2", "javascript:alert(1)",
                                 "https://arxiv.org/html/2410.12345v1", "https://arxiv.org/html/2410.12345v2?x=1"])
def test_html_availability_binds_origin_and_exact_version(href):
    assert catalog.official_html_link(href, "2410.12345v2") is None


def test_source_listing_has_true_and_false_availability():
    result = catalog.listing_links('''<dl><dt><a href="/abs/2410.12345">x</a>
    <a href="https://arxiv.org/html/2410.12345v2">HTML</a></dt>
    <dt><a href="/abs/2410.12346">y</a><a href="/pdf/2410.12346">PDF</a></dt></dl>''')
    assert result == {"2410.12345": "https://arxiv.org/html/2410.12345v2", "2410.12346": None}


def test_reader_retains_notes_vector_figures_math_and_correct_relative_assets():
    from backend.app.catalog_reader import sanitize_article
    source = '''<article class="ltx_document"><h1>Paper</h1>
    <p>Claim <a class="ltx_ref" href="#bib.bib1">[1]</a>
    <math alttext="x^2"><msup><mi>x</mi><mn>2</mn></msup></math></p>
    <span class="ltx_note" id="note"><sup>1</sup><span class="ltx_note_outer">Complete footnote.</span></span>
    <figure><img src="2410.12345v2/Figures/plot.png" style="aspect-ratio:2/1;width:100%;position:fixed"/>
    <object type="image/svg+xml" data="2410.12345v2/vector.svg" width="480" height="240"></object>
    <svg viewBox="0 0 10 10"><defs><path id="shape" d="M0 0 L10 10"/></defs>
    <use href="#shape" style="stroke:red;fill:url(#shape)" onclick="steal()"/>
    <image href="2410.12345v2/Figures/chart.png" width="20" height="10"/>
    <image href="https://evil.example/tracker.png"/></svg></figure>
    <section class="ltx_bibliography"><li id="bib.bib1">The complete reference.</li></section></article>'''
    article = sanitize_article(source,paper().html_url)
    assert [img['src'] for img in article.select('img')] == [
        'https://arxiv.org/html/2410.12345v2/Figures/plot.png',
        'https://arxiv.org/html/2410.12345v2/vector.svg']
    assert article.select_one('.ltx_note_outer').text=='Complete footnote.'
    assert article.select_one('.ltx_note')['tabindex']=='0'
    assert article.math['alttext']=='x^2' and article.select_one('msup')
    assert article.select_one('a')['href']=='#pl-bib.bib1'
    assert article.select_one('#pl-bib\\.bib1').text=='The complete reference.'
    assert article.select_one('svg')['viewbox']=='0 0 10 10'
    assert article.select_one('use')['href']=='#pl-shape'
    assert len(article.select('svg image'))==1
    assert article.select_one('svg image')['href']=='https://arxiv.org/html/2410.12345v2/Figures/chart.png'
    assert 'fill:url(#pl-shape)' in article.select_one('use')['style']
    assert 'aspect-ratio:2/1' in article.img['style'] and 'position' not in article.img['style']
    assert not article.select('[onclick], object, script')


@pytest.mark.asyncio
@pytest.mark.parametrize('actual',['2410.12345v3','2410.54321v2'])
async def test_direct_identifier_search_rejects_wrong_source_identity(monkeypatch,actual):
    async def fetch(url,params=None,ttl=900):
        assert 'api/query' in url
        return Document(feed([(actual,'cs.AI','2024-10-10T00:00:00Z')],1),time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    with pytest.raises(HTTPException) as error:
        await catalog.discover('2410.12345v2',[],'newest',None,None,None,12)
    assert error.value.status_code==502


@pytest.mark.asyncio
async def test_html_only_page_can_be_empty_but_still_continue(monkeypatch):
    async def fetch(url, params=None, ttl=900):
        if "api/query" in url:
            start = params["start"]
            assert params["search_query"].startswith("(cat:cs.* OR cat:stat.ML)")
            body = feed([(f"2410.{12345 + start:05}v1", "cs.AI", "2024-10-10T00:00:00Z")], total=2)
        elif "/list/" in url:
            body = '<dl><dt><a href="/abs/2410.12345">x</a></dt><dt><a href="/abs/2410.12346">y</a><a href="/html/2410.12346v1">HTML</a></dt></dl>'
        else:
            assert "/abs/2410.12345v1" in url
            body = '<meta name="citation_arxiv_id" content="2410.12345">'
        return Document(body, time.time(), "live")
    monkeypatch.setattr(catalog, "fetch_document", fetch)
    page = await catalog.discover("", [], "newest", None, None, None, 1)
    assert page.papers == [] and page.has_more and page.scanned == 1
    page2 = await catalog.discover("", [], "newest", None, None, page.next_cursor, 1)
    assert page2.papers[0].id == "2410.12346v1" and not page2.has_more
    with pytest.raises(HTTPException):
        await catalog.discover("different", [], "newest", None, None, page.next_cursor, 1)


@pytest.mark.asyncio
async def test_chronological_cursor_crosses_30000_without_dropping_same_day(monkeypatch):
    captured = []
    async def fetch(url, params=None, ttl=900):
        if "api/query" in url:
            captured.append(params)
            return Document(feed([("2410.12345v1", "cs.AI", "2024-10-10T12:00:00Z")], 50000), time.time(), "live")
        return Document('<meta name="citation_arxiv_id" content="2410.12345"><a href="/html/2410.12345v1">HTML</a>', time.time(), "live")
    monkeypatch.setattr(catalog, "fetch_document", fetch)
    first = await catalog.discover("", [], "newest", None, None, None, 1)
    state = json.loads(__import__("base64").urlsafe_b64decode(first.next_cursor + "=" * (-len(first.next_cursor) % 4)))
    state.update(s=29999, day="2024-10-10", day_seen=17)
    page = await catalog.discover("", [], "newest", None, None, catalog.encode_cursor(state), 1)
    state2 = catalog.decode_cursor(page.next_cursor, state["h"])
    assert state2["s"] == 18 and state2["hi"] == "2024-10-10"
    await catalog.discover("", [], "newest", None, None, page.next_cursor, 1)
    assert captured[-1]["start"] == 18 and "TO 202410102359" in captured[-1]["search_query"]


def test_reader_keeps_math_figures_tables_and_safe_jump_locations():
    body = '''<article class="ltx_document" onclick="alert(1)">
    <script>alert(1)</script><style>.reader{display:none}</style><iframe src="https://evil.example"></iframe>
    <section class="ltx_section" id="S1"><h2>1 Introduction</h2>
    <p id="S1.p1" style="position:fixed" onmouseover="steal()">This is research with
    <math alttext="x^2"><msup><mi>x</mi><mn>2</mn></msup></math> and enough text for retrieval.</p>
    <a href="javascript:alert(1)">bad link</a><a href="#S1">section</a>
    <figure id="F1"><img src="x1.png" onerror="steal()"><img src="https://evil.example/pixel">
    <figcaption>A figure caption with sufficient explanatory source text.</figcaption></figure>
    <figure><table><tr><td>Safe table with results</td></tr></table></figure></section></article>'''
    document = parse_reader(paper(), body, time.time(), "live")
    soup = BeautifulSoup(document.content_html, "html.parser")
    assert not soup.select("script, style, iframe")
    assert not any(k.startswith("on") or k == "style" for node in soup.find_all(True) for k in node.attrs)
    assert not soup.select('a[href^="javascript:"]')
    assert soup.select_one('a[href="#pl-S1"]')
    assert len(soup.select("img")) == 1
    assert soup.img["src"] == "https://arxiv.org/html/x1.png"
    assert soup.select_one("math msup") and soup.select_one("table")
    assert document.ingest.version == "v2" and len(document.ingest.paragraphs) == 3
    assert "$x^2$" in document.ingest.paragraphs[0].text
    for paragraph in document.ingest.paragraphs:
        assert soup.find(id=paragraph.locator.element_id)


@pytest.mark.asyncio
async def test_cache_is_real_bounded_source_data_and_failures_are_explicit(monkeypatch):
    url = "https://export.arxiv.org/api/query"
    catalog._cache_read("init")
    body = feed([("2410.12345v2", "cs.AI", "2024-10-10T00:00:00Z")])
    catalog._cache_write(url, body)
    doc = await catalog.fetch_document(url)
    assert doc.state == "cached" and doc.body == body
    catalog._cache_write(url, body, time.time() - 2000)
    # Expire both cache layers; a stale writer cannot downgrade shared metadata.
    from backend.app.retrieval.arxiv_gateway import gateway, canonical_key
    with gateway().db() as shared:
        shared.execute('UPDATE metadata SET fetched_at=? WHERE cache_key=?', (time.time() - 2000, canonical_key(url)))
    class BrokenClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): raise httpx.ConnectError("offline")
        async def __aexit__(self, *args): pass
    monkeypatch.setattr(catalog.httpx, "AsyncClient", BrokenClient)
    monkeypatch.setattr(catalog.scholarly, "_last_arxiv_request", 0)
    assert (await catalog.fetch_document(url)).state == "stale"
    with pytest.raises(HTTPException) as failure:
        await catalog.fetch_document("https://arxiv.org/abs/2410.11111")
    assert failure.value.status_code == 503
    with pytest.raises(ValueError):
        await catalog.fetch_document("https://evil.example/metadata")


def test_reader_preserves_svg_foreignobject_math_and_clears_object_children():
    from backend.app.catalog_reader import sanitize_article
    source = '''<article class="ltx_document">
    <object type="image/svg+xml" data="2410.12345v2/diagram.svg" width="320" height="160">
      <span class="fallback">Diagram fallback text</span>
    </object>
    <svg class="ltx_picture" width="400" height="200">
      <foreignobject width="300" height="100" overflow="visible" style="--ltx-fo-width:20em;font-size:10pt" transform="matrix(1 0 0 -1 0 8)">
        <span class="ltx_text">Label <math><mi>x</mi></math></span>
      </foreignobject>
    </svg></article>'''
    article = sanitize_article(source, paper().html_url)
    img = article.select_one("img")
    assert img is not None and img["src"] == "https://arxiv.org/html/2410.12345v2/diagram.svg"
    assert list(img.children) == []
    fo = article.select_one("svg foreignobject")
    assert fo is not None and fo.select_one("math mi").text == "x"
    assert "--ltx-fo-width:20em" in fo.get("style", "")


def test_reader_strips_ltx_error_macros_cleans_alt_and_links_concatenated_urls():
    from backend.app.catalog_reader import sanitize_article, _source_text
    source = '''<article class="ltx_document">
    <div class="ltx_para" id="p1">
      <span class="ltx_ERROR undefined">\\affiliations</span>
      <p class="ltx_p" id="p1.2"><sup>1</sup>Test University
      <span class="ltx_ERROR undefined">\\authornote</span>Work done at Lab
      <span class="ltx_ERROR undefined">\\addlink</span>
      <img src="2410.12345v2/icon.png" width="14" height="14" alt="[Uncaptioned image]">
      Demohttps://example.org/demo
      <span class="ltx_ERROR undefined">\\addlink</span>
      <object type="image/svg+xml" data="2410.12345v2/hf.svg" width="15" height="14"></object>
      Hugging Facehttps://huggingface.co/test/model
      <span class="ltx_ERROR undefined">\\teaser</span>
      <img src="2410.12345v2/teaser.png" width="480" height="200" alt="[Uncaptioned image]">
      </p>
    </div></article>'''
    article = sanitize_article(source, paper().html_url)
    assert not article.select(".ltx_ERROR")
    text = _source_text(article)
    for macro in ("\\affiliations", "\\authornote", "\\addlink", "\\teaser", "[Uncaptioned image]", "Vector figure"):
        assert macro not in text
    assert "Demo https://example.org/demo" in text
    assert "Hugging Face https://huggingface.co/test/model" in text
    links = [a["href"] for a in article.select("a[href]")]
    assert "https://example.org/demo" in links
    assert "https://huggingface.co/test/model" in links
    imgs = article.select("img")
    assert imgs[0]["alt"] == "" and "pl-inline-icon" in imgs[0].get("class", [])
    assert imgs[1]["alt"] == "" and "pl-inline-icon" in imgs[1].get("class", [])
    assert imgs[2]["alt"] == "Paper figure"


def test_long_paper_over_512_chunks_passes_limits():
    from backend.app.core.db import get_connection
    from backend.app.core.schemas import PaperIngestRequest, ParagraphInput, SectionInput
    from backend.app.ingest import _ingest_paper

    paras = [
        ParagraphInput(
            id=f"p{i}",
            section_id="s1",
            section_path="1 Intro",
            order=i,
            text=f"Paragraph {i}: experimental analysis across long sequence benchmark.",
        )
        for i in range(520)
    ]
    req = PaperIngestRequest(
        title="Long Paper Benchmark",
        arxiv_id="2407.21783",
        version="v3",
        canonical_url="https://arxiv.org/html/2407.21783v3",
        sections=[SectionInput(id="s1", heading="1 Intro", path="1 Intro", order=0)],
        paragraphs=paras,
    )
    res = _ingest_paper(req, owner_id="u-long", content_hash="h-long", source=None)
    assert res.index_status == "ready" and res.lexical_ready is True
    with get_connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM artifact_chunks ac JOIN papers p ON p.artifact_id = ac.artifact_id WHERE p.paper_id = ?",
            (res.paper_id,),
        ).fetchone()[0]
    assert count >= 520


@pytest.mark.asyncio
async def test_catalog_recovers_retryable_metadata_failure_and_honors_retry_after(monkeypatch):
    requests = []
    sleeps = []
    async def sleep(delay): sleeps.append(delay)
    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(503 if len(requests)==1 else 200,
            headers={'Retry-After':'4'} if len(requests)==1 else {},
            content=b'upstream unavailable' if len(requests)==1 else feed([],0).encode())
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def session():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client
    monkeypatch.setattr(catalog,'http_session',session)
    monkeypatch.setattr(catalog.asyncio,'sleep',sleep)
    doc = await catalog.fetch_document('https://export.arxiv.org/api/query',{'search_query':'cat:cs.AI'})
    assert catalog.parse_atom(doc.body) == ([],0)
    assert len(requests)==2
    assert any(delay>=4 for delay in sleeps)


@pytest.mark.asyncio
async def test_atom_outage_never_scrapes_website(monkeypatch):
    async def fetch(url, params=None, ttl=900):
        assert url == "https://export.arxiv.org/api/query"
        raise HTTPException(503, "Atom outage")
    monkeypatch.setattr(catalog, "fetch_document", fetch)
    with pytest.raises(HTTPException) as failure:
        await catalog.discover("verified", ["cs.LG"], "newest", date(2024,1,1), date(2024,12,31), None, 12)
    assert failure.value.status_code == 503


@pytest.mark.asyncio
async def test_distinguishes_unavailable_html_from_temporary_failure_and_rechecks(monkeypatch):
    # Paper 1: verified HTML; Paper 2: authoritative no-HTML; Paper 3: temporary 503 then recovers on recheck.
    fail_third = {"active": True}

    async def fetch(url, params=None, ttl=900):
        if "api/query" in url:
            body = feed(
                [
                    ("2502.10001v1", "cs.AI", "2025-02-01T10:00:00Z"),
                    ("2502.10002v1", "cs.AI", "2025-02-01T09:00:00Z"),
                    ("2502.10003v1", "cs.AI", "2025-02-01T08:00:00Z"),
                ],
                total=3,
            )
            return Document(body, time.time(), "live")
        if "/list/" in url:
            raise HTTPException(503, "listing skipped")
        if "2502.10001v1" in url:
            return Document(
                '<meta name="citation_arxiv_id" content="2502.10001"><a href="/html/2502.10001v1">HTML</a>',
                time.time(),
                "live",
            )
        if "2502.10002v1" in url:
            return Document(
                '<meta name="citation_arxiv_id" content="2502.10002">',
                time.time(),
                "live",
            )
        if "2502.10003v1" in url:
            if fail_third["active"]:
                raise HTTPException(503, "temporary arXiv hiccup")
            return Document(
                '<meta name="citation_arxiv_id" content="2502.10003"><a href="/html/2502.10003v1">HTML</a>',
                time.time(),
                "live",
            )
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(catalog, "fetch_document", fetch)
    page = await catalog.discover("reliability", ["cs.AI"], "relevance", None, None, None, 12)
    assert [p.id for p in page.papers] == ["2502.10001v1"]
    assert page.html_checks.verified_count == 1
    assert page.html_checks.unavailable_count == 1
    assert page.html_checks.failed_count == 1
    assert page.html_checks.failed_ids == ["2502.10003v1"]
    assert any("could not be checked" in w for w in page.warnings)
    # Paper 2 is authoritatively unavailable; Paper 3 must NOT be cached as unavailable.
    assert catalog.gateway().is_unavailable("2502.10002v1") is True
    assert catalog.gateway().is_unavailable("2502.10003v1") is False

    # Now arXiv recovers: targeted recheck verifies ONLY paper 3 cleanly.
    fail_third["active"] = False
    with TestClient(app) as client:
        res = client.post("/api/v1/catalog/recheck", json={"paper_ids": ["2502.10003v1"]})
    assert res.status_code == 200
    data = res.json()
    assert [p["id"] for p in data["papers"]] == ["2502.10003v1"]
    assert data["unavailable_ids"] == []
    assert data["failed_ids"] == []
