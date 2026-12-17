from types import SimpleNamespace

import pytest
from backend.app.retrieval.scholarly import (
    ScholarlyPaper,
    lookup_scholarly_paper,
    parse_arxiv_atom,
    parse_arxiv_search,
    parse_semantic_scholar,
    search_external_scholarly,
    title_matches,
    _SCHOLARLY_CACHE,
)
from backend.app.core.schemas import EvidenceItem

SAMPLE_ARXIV_ATOM = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2001.04451v1</id>
    <title>Reformer: The Efficient Transformer</title>
    <summary>Large Transformer models routinely achieve state-of-the-art results but training can be prohibitively expensive.</summary>
    <published>2020-01-13T18:00:00Z</published>
    <author><name>Nikita Kitaev</name></author>
    <author><name>Lukasz Kaiser</name></author>
    <link href="https://arxiv.org/abs/2001.04451v1" rel="alternate" type="text/html"/>
  </entry>
</feed>
"""


def test_parse_arxiv_atom():
    papers = parse_arxiv_atom(SAMPLE_ARXIV_ATOM)
    assert len(papers) == 1
    p = papers[0]
    assert p.paper_id == "arxiv:2001.04451v1"
    assert p.title == "Reformer: The Efficient Transformer"
    assert "Nikita Kitaev" in p.authors
    assert p.year == 2020
    assert "Large Transformer models" in p.abstract
    assert p.url == "https://arxiv.org/abs/2001.04451v1"


@pytest.mark.parametrize('empty_title',['<title/>','<title>   </title>'])
def test_arxiv_record_without_a_title_is_not_given_an_invented_title(empty_title):
    malformed = SAMPLE_ARXIV_ATOM.replace('<title>Reformer: The Efficient Transformer</title>',empty_title)
    assert parse_arxiv_atom(malformed) == []


SAMPLE_ARXIV_SEARCH = '''
<li class="arxiv-result">
    <p class="list-title"><a href="https://arxiv.org/abs/2307.08691">arXiv:2307.08691</a></p>
    <p class="title">FlashAttention-2: Faster Attention with Better Parallelism and Work Partitioning</p>
    <p class="authors">Authors: <a>Tri Dao</a></p>
    <p class="abstract"><span class="abstract-full">We improve parallelism.
        <a href="#">Show less</a><span class="is-sr-only">Interface text</span></span></p>
    <p class="is-size-7">Submitted 17 July, 2023</p>
</li>
'''


def test_official_search_html_extracts_only_absolute_arxiv_records_and_paper_text():
    foreign = SAMPLE_ARXIV_SEARCH.replace('https://arxiv.org/abs/', 'https://arxiv.org.example/abs/')
    malformed = SAMPLE_ARXIV_SEARCH.replace('2307.08691', 'not-an-id')
    [paper] = parse_arxiv_search(foreign + malformed + SAMPLE_ARXIV_SEARCH)
    assert paper.paper_id == 'arxiv:2307.08691'
    assert paper.url == 'https://arxiv.org/abs/2307.08691'
    assert paper.authors == ['Tri Dao'] and paper.year == 2023
    assert paper.abstract == 'We improve parallelism.'
    assert title_matches('FlashAttention 2', paper.title)
    assert title_matches('BigBird', 'Big Bird: Transformers for Longer Sequences')
    assert not title_matches('FlashAttention-3', paper.title)
    assert not title_matches('Flash', paper.title)


@pytest.mark.asyncio
async def test_discovery_avoids_website_when_export_api_fails(monkeypatch):
    calls = []
    async def fetch(url, params=None, **kw):
        calls.append((url, params))
        if 'export.arxiv.org' in url:
            raise RuntimeError('API unavailable')
        return SimpleNamespace(body=SAMPLE_ARXIV_SEARCH)
    monkeypatch.setattr('backend.app.catalog.fetch_document', fetch)
    _SCHOLARLY_CACHE.clear()
    papers = await search_external_scholarly('FlashAttention parallelism', force_mock=False)
    assert not papers
    assert [url for url, _ in calls] == ["https://export.arxiv.org/api/query"]


@pytest.mark.asyncio
async def test_exact_arxiv_lookup_checks_official_id_before_returning_evidence(monkeypatch):
    from backend.app.core.config import get_settings

    discovery = []

    async def official_document(url, params=None, ttl=None):
        discovery.append((url, params))
        if url.endswith('/api/query'):
            return SimpleNamespace(body=SAMPLE_ARXIV_ATOM.replace('Reformer: The Efficient Transformer','FlashAttention-2').replace('2001.04451v1','2307.08691'))
        return SimpleNamespace(body='''
            <meta name="citation_arxiv_id" content="2307.08691v2">
            <meta name="citation_title" content="FlashAttention-2">
            <meta name="citation_author" content="Tri Dao">
            <meta name="citation_date" content="2023/07/17">
            <blockquote class="abstract"><span>Abstract:</span> We improve parallelism.</blockquote>
        ''')

    monkeypatch.setenv('MOCK_PROVIDERS', 'false')
    get_settings.cache_clear()
    monkeypatch.setattr('backend.app.catalog.fetch_document', official_document)

    paper = await lookup_scholarly_paper('arXiv:2307.08691v2')
    assert paper.paper_id == 'arxiv:2307.08691v2'
    assert paper.url == 'https://arxiv.org/abs/2307.08691v2'
    assert paper.abstract == 'We improve parallelism.'
    assert paper.authors == ['Tri Dao'] and paper.year == 2023
    assert await lookup_scholarly_paper('2205.14135') is None
    title_hit = await lookup_scholarly_paper('FlashAttention-2')
    assert title_hit.paper_id == 'arxiv:2307.08691'
    assert await lookup_scholarly_paper('FlashAttention-3') is None
    assert [url for url, _ in discovery] == [
        'https://arxiv.org/abs/2307.08691v2', 'https://arxiv.org/abs/2205.14135',
        'https://export.arxiv.org/api/query', 'https://export.arxiv.org/api/query',
    ]
    assert discovery[2][1]['search_query'] == 'ti:"FlashAttention-2"'


def test_scholarly_paper_to_evidence_item():
    paper = ScholarlyPaper(
        paper_id="arxiv:2001.04451",
        title="Reformer: The Efficient Transformer",
        authors=["Nikita Kitaev", "Lukasz Kaiser"],
        year=2020,
        abstract="Reformer reduces memory complexity using locality-sensitive hashing.",
        url="https://arxiv.org/abs/2001.04451",
    )
    ev = paper.to_evidence_item(rank=2)
    assert isinstance(ev, EvidenceItem)
    assert ev.passage_id == "ext_arxiv_2001.04451"
    assert ev.rank == 2
    assert "Reformer" in ev.section_heading
    assert "External Scholarly Literature" in ev.section_path
    assert ev.locator.xpath == "https://arxiv.org/abs/2001.04451"
    assert "Locality-sensitive hashing" in ev.text.lower() or "reformer" in ev.text.lower()


def test_semantic_scholar_skips_malformed_records_without_losing_valid_sources():
    source_id = 'a'*40
    valid = dict(paperId=source_id,title='API source title',abstract='API source abstract',
        authors=[None,{'name':'Source Author'}],year=2024,externalIds={'ArXiv':'2205.14135'})
    papers = parse_semantic_scholar({'data':[None,dict(valid,title=123),dict(valid,abstract=None),valid]})
    assert len(papers) == 1
    assert papers[0].authors == ['Source Author']
    assert papers[0].url == 'https://arxiv.org/abs/2205.14135'
    assert parse_semantic_scholar({'data':None}) == []
    assert parse_semantic_scholar({'data':[dict(valid,paperId='../invented-id')]}) == []
    fallback = parse_semantic_scholar({'data':[dict(valid,externalIds={'ArXiv':'invented/../paper'},year={})]})[0]
    assert fallback.paper_id == 'ss:'+source_id
    assert fallback.url == 'https://www.semanticscholar.org/paper/'+source_id
    assert fallback.year is None


@pytest.mark.asyncio
async def test_search_external_scholarly_mock():
    _SCHOLARLY_CACHE.clear()
    results = await search_external_scholarly("efficient transformer attention", max_results=2, force_mock=True)
    assert len(results) <= 2
    assert len(results) > 0
    assert any("transformer" in r.title.lower() or "attention" in r.title.lower() for r in results)


@pytest.mark.asyncio
async def test_search_external_scholarly_caching():
    _SCHOLARLY_CACHE.clear()
    res1 = await search_external_scholarly("flash attention", max_results=2, force_mock=True)
    assert not _SCHOLARLY_CACHE  # Fixtures must never populate the live cache.
    res2 = await search_external_scholarly("flash attention", max_results=2, force_mock=True)
    assert res1 == res2


@pytest.fixture
def paper():
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.schemas import PaperIngestRequest
    req = PaperIngestRequest(title="Test", arxiv_id="test", canonical_url="https://arxiv.org/abs/test",
                            sections=[], paragraphs=[])
    store_paper_and_chunks("test_paper", "test_owner", req, "hash", [])


@pytest.mark.asyncio
async def test_bounded_agent_research_extension_flow(tmp_path, monkeypatch):
    from backend.app.agent.runs import create_or_get_run, _active_run_tasks, get_run
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.schemas import PaperIngestRequest, SectionInput, ParagraphInput

    paper_req = PaperIngestRequest(
        title="Attention Is All You Need",
        arxiv_id="1706.03762",
        version="v7",
        canonical_url="https://arxiv.org/abs/1706.03762",
        sections=[
            SectionInput(id="sec1", heading="1 Introduction", path="1 Introduction", order=1),
            SectionInput(id="sec5", heading="5 Conclusion", path="5 Conclusion", order=2),
        ],
        paragraphs=[
            ParagraphInput(
                id="p1",
                section_id="sec1",
                section_path="1 Introduction",
                order=1,
                text="The Transformer relies entirely on self-attention to compute representations.",
            ),
            ParagraphInput(
                id="p2",
                section_id="sec5",
                section_path="5 Conclusion",
                order=2,
                text="A limitation of self-attention is its quadratic computational complexity with respect to sequence length.",
            ),
        ],
    )
    from backend.app.retrieval.chunking import chunk_paper
    chunks = chunk_paper(paper_req.paragraphs, paper_id="1706.03762")
    store_paper_and_chunks("1706.03762", "owner_ext_test", paper_req, "hash_ext", chunks)

    res, _, _ = await create_or_get_run(
        AgentRunRequest(
            request_id="req_ext_test",
            paper_id="1706.03762",
            question="Based on this paper, compare with other papers on sparse attention and suggest directions.",
            external_search="on",
        ),
        "owner_ext_test",
    )
    await _active_run_tasks[("owner_ext_test", res.run_id)]
    result = get_run(res.run_id, "owner_ext_test")

    assert result.status.value in ("completed", "partial")
    assert len(result.answer_blocks) > 0
    assert result.serving_model is None
    assert any(ev.passage_id.startswith("ext_") for ev in result.evidence)


@pytest.mark.asyncio
async def test_resolve_primary_paper_disambiguates_via_openalex(monkeypatch):
    import httpx
    from backend.app.core.config import get_settings
    from backend.app.retrieval.scholarly import resolve_primary_paper, _OPENALEX_CACHE

    _OPENALEX_CACHE.clear()
    monkeypatch.setenv("SEMAGIST_OPENALEX", "true")
    monkeypatch.setenv("SEMAGIST_OPENALEX_ABSTRACT_AI", "true")
    monkeypatch.setenv("OPENALEX_API_KEY", "test")
    monkeypatch.setenv("OPENALEX_DAILY_REQUESTS", "1")
    monkeypatch.setenv("MOCK_PROVIDERS", "false")
    get_settings.cache_clear()

    def inv(text):
        idx = {}
        for pos, w in enumerate(text.split()):
            idx.setdefault(w, []).append(pos)
        return idx

    works = [
        {
            "id": "https://openalex.org/W1",
            "doi": "https://doi.org/10.1000/cloud",
            "title": "BigBird: Big Data Storage and Analytics at Scale in Hybrid Cloud",
            "publication_year": 2022,
            "cited_by_count": 3,
            "authorships": [{"author": {"display_name": "Cloud Author"}}],
            "abstract_inverted_index": inv("Hybrid cloud storage analytics platform for enterprise workloads."),
            "ids": {},
            "locations": [],
        },
        {
            "id": "https://openalex.org/W2",
            "doi": "https://doi.org/10.48550/arxiv.2007.14062",
            "title": "Big Bird: Transformers for Longer Sequences",
            "publication_year": 2020,
            "cited_by_count": 3970,
            "authorships": [{"author": {"display_name": "Manzil Zaheer"}}],
            "abstract_inverted_index": inv("Sparse attention mechanism reduces quadratic complexity of transformer models on long sequences."),
            "ids": {"doi": "https://doi.org/10.48550/arxiv.2007.14062"},
            "locations": [{"landing_page_url": "http://arxiv.org/abs/2007.14062"}],
        },
    ]

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real_client(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"results": works})),
            **kw,
        ),
    )

    resolved = await resolve_primary_paper("BigBird", context_query="efficient long-context attention transformer")
    assert resolved is not None
    assert resolved.paper_id == "arxiv:2007.14062"
    assert resolved.title == "Big Bird: Transformers for Longer Sequences"
    assert resolved.url == "https://arxiv.org/abs/2007.14062"
