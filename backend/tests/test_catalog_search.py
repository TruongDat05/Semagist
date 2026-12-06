"""Search regressions exercise real discovery, source pacing and cache paths."""

import asyncio
from contextlib import asynccontextmanager
from datetime import date
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
import httpx
import pytest

from backend.app import catalog
from backend.tests.test_catalog import abstract_page, feed


@pytest.mark.asyncio
async def test_six_uncached_html_checks_complete_without_nested_semaphore_deadlock(monkeypatch):
    ids = [f"2410.{12345 + n}v1" for n in range(6)]

    def handler(request):
        if request.url.path == '/api/query':
            return httpx.Response(200, text=feed([(pid, 'cs.AI', '2024-10-10T15:00:00Z') for pid in ids], 6))
        pid = request.url.path.rsplit('/', 1)[-1]
        return httpx.Response(200, text=abstract_page(pid, 'Thu, 10 Oct 2024 15:00:00'))

    @asynccontextmanager
    async def session():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    monkeypatch.setattr(catalog, 'http_session', session)
    monkeypatch.setattr(catalog.scholarly, '_last_arxiv_request', 0)
    monkeypatch.setattr(catalog.scholarly, '_last_html_request', 0)
    page = await asyncio.wait_for(catalog.discover('graph', [], 'relevance', None, None, None, 6), 3)
    assert {p.id for p in page.papers} == set(ids)


@pytest.mark.asyncio
@pytest.mark.parametrize('title', ['Attention Is All You Need', 'Attention: Is All You Need?'])
async def test_html_search_keeps_multiterm_query_together_and_prioritizes_exact_title(monkeypatch, title):
    calls = []

    async def fetch(url, params=None, ttl=900):
        calls.append((url, params))
        if '/api/query' in url:
            raise HTTPException(503, 'Atom unavailable')
        if '/search/' in url:
            # Splitting common title words into independent AND terms loses
            # papers when arXiv drops stop words from its index.
            if params.get('terms-1-term') or 'Attention Is All You Need' not in params.get('terms-0-term', ''):
                return catalog.Document('<h1>Sorry, your query returned no results</h1>', time.time(), 'live')
            return catalog.Document(f'''<h1>Showing 1–2 of 2 results</h1>
                <li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12346">arXiv</a></p><p class="title">Attention Is All You Need for Graphs</p></li>
                <li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12345">arXiv</a></p><p class="title">{title}</p></li>''', time.time(), 'live')
        pid = url.rsplit('/', 1)[-1] + 'v1'
        return catalog.Document(abstract_page(pid, 'Thu, 10 Oct 2024 15:00:00'), time.time(), 'live')

    monkeypatch.setattr(catalog, 'fetch_document', fetch)
    page = await catalog.discover(title, [], 'relevance', None, None, None, 2)
    assert [p.id for p in page.papers] == ['2410.12345v1', '2410.12346v1']
    assert len([url for url, _ in calls if '/search/' in url]) == 1


@pytest.mark.asyncio
async def test_latest_day_search_starts_with_recent_window_and_streams_before_full_day(monkeypatch):
    ranges = []
    events = []
    slow_finished = False

    async def fetch(url, params=None, ttl=900):
        nonlocal slow_finished
        if '/api/query' in url:
            raise HTTPException(503, 'Atom unavailable')
        if '/search/' in url:
            ranges.append((params['date-from_date'], params['date-to_date']))
            if not (params['date-from_date'] <= '2024-10-10' < params['date-to_date']):
                return catalog.Document('<h1>Sorry, your query returned no results</h1>', time.time(), 'live')
            return catalog.Document('''<h1>Showing 1–2 of 2 results</h1>
                <li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12345">arXiv</a></p></li>
                <li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12346">arXiv</a></p></li>''', time.time(), 'live')
        if '12346' in url:
            await asyncio.sleep(.03)
            slow_finished = True
        pid = url.rsplit('/', 1)[-1] + 'v1'
        return catalog.Document(abstract_page(pid, 'Thu, 10 Oct 2024 15:00:00'), time.time(), 'live')

    async def progress(event):
        if event['type'] in ('paper', 'snapshot'):
            events.append((event, slow_finished))

    monkeypatch.setattr(catalog, 'fetch_document', fetch)
    page = await catalog.discover('', ['cs.AI'], 'newest', None, date(2024, 10, 10), None, 2, progress)
    assert page.papers
    assert ranges[0][0] >= '2024-10-03', 'Default discovery must not bisect 35 years before showing a paper'
    assert any(not finished for _, finished in events), 'A verified paper must be visible while other abstracts are still pending'


@pytest.mark.asyncio
async def test_completed_public_page_cache_skips_failed_upstream_on_repeat(monkeypatch):
    calls = []

    async def fetch(url, params=None, ttl=900):
        calls.append(url)
        if '/api/query' in url:
            return catalog.Document(feed([('2410.12345v1', 'cs.AI', '2024-10-10T15:00:00Z')], 1), time.time(), 'live')
        return catalog.Document(abstract_page('2410.12345v1', 'Thu, 10 Oct 2024 15:00:00'), time.time(), 'live')

    monkeypatch.setattr(catalog, 'fetch_document', fetch)
    first = await catalog.discover('graph', [], 'relevance', None, None, None, 1)
    calls.clear()
    second = await catalog.discover('graph', [], 'relevance', None, None, None, 1)
    assert [p.id for p in second.papers] == [p.id for p in first.papers]
    assert not calls
    assert second.cache_status == 'cached'
    assert second.fetched_at == first.fetched_at


@pytest.mark.asyncio
async def test_newest_prefix_uses_revision_bound_and_continues_partial_snapshot_without_gaps(monkeypatch):
    offsets, abstracts = [], []
    submitted = datetime(2024, 10, 10, 22, tzinfo=timezone.utc)

    async def fetch(url, params=None, ttl=900):
        if '/search/' in url:
            offset = params['start']
            offsets.append(offset)
            entries = ''.join(f'<li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.{12345+i}">arXiv</a></p></li>' for i in range(offset, min(offset+50, 120)))
            return catalog.Document(f'<h1>Showing 1–50 of 120 results</h1>{entries}', time.time(), 'live')
        identifier = url.rsplit('/', 1)[-1]
        index = int(identifier.split('.')[1])-12345
        abstracts.append(identifier)
        stamp = (submitted-timedelta(minutes=index)).strftime('%a, %d %b %Y %H:%M:%S')
        # The most recently revised entry was originally submitted earlier.
        body = abstract_page(identifier+('v2' if index == 0 else 'v1'),
            'Thu, 10 Oct 2024 00:01:00' if index == 0 else stamp,
            'Thu, 10 Oct 2024 23:00:00' if index == 0 else None)
        return catalog.Document(body, time.time(), 'live')

    monkeypatch.setattr(catalog, 'fetch_document', fetch)
    state = {'s': 0, 'lo': '2024-10-10', 'hi': '2024-10-10', 'html_day': '2024-10-10'}
    first, total, _, _ = await catalog.official_search_page('', [], 'newest', state, 12)
    assert [p.id for p in first] == [f'2410.{12345+i}v1' for i in range(1, 13)]
    assert total == 120
    assert len(abstracts) == 50, 'Do not download the entire day after proving the first page'
    state['s'] = 12
    second, _, _, _ = await catalog.official_search_page('', [], 'newest', state, 12)
    assert [p.id for p in second] == [f'2410.{12345+i}v1' for i in range(13, 25)]
    assert len(abstracts) == 50, 'A pinned proven prefix needs no new source requests'
    state['s'] = 48
    later, _, _, _ = await catalog.official_search_page('', [], 'newest', state, 12)
    assert [p.id for p in later] == [f'2410.{12345+i}v1' for i in range(49, 61)]
    assert 50 in offsets and 100 not in offsets


@pytest.mark.asyncio
@pytest.mark.parametrize('retry_after', [30, 180])
async def test_source_rate_limit_stops_other_uncached_requests_but_preserves_cached_documents(monkeypatch, retry_after):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(429, headers={'Retry-After': str(retry_after)})

    @asynccontextmanager
    async def session():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    monkeypatch.setattr(catalog, 'http_session', session)
    monkeypatch.setattr(catalog.scholarly, '_last_html_request', 0)
    for pid in ['2410.12345', '2410.12346']:
        with pytest.raises(HTTPException) as failure:
            await catalog.fetch_document('https://arxiv.org/abs/'+pid)
        assert failure.value.status_code == 503
    assert len(calls) == 1
    assert catalog._SOURCE_BACKOFF[asyncio.get_running_loop()]['arxiv.org']-time.monotonic() >= retry_after-1
    catalog._cache_write('https://arxiv.org/abs/2410.12347', abstract_page('2410.12347v1', 'Thu, 10 Oct 2024 15:00:00'))
    cached = await catalog.fetch_document('https://arxiv.org/abs/2410.12347')
    assert cached.state == 'cached' and len(calls) == 1


@pytest.mark.asyncio
async def test_author_search_targets_author_metadata_instead_of_papers_mentioning_the_name(monkeypatch):
    fields = []

    async def fetch(url, params=None, ttl=900):
        if '/api/query' in url:
            raise HTTPException(503, 'Atom unavailable')
        if '/search/' in url:
            fields.append(params['terms-0-field'])
            return catalog.Document('''<h1>Showing 1–2 of 2 results</h1><li class="arxiv-result">
                <p class="list-title"><a href="https://arxiv.org/abs/2410.12345">arXiv</a></p>
                <p class="authors">Ashish Vaswani</p></li>
                <li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12346">arXiv</a></p></li>''', time.time(), 'live')
        pid = url.rsplit('/', 1)[-1]
        name = 'Vaswani, Ashish' if pid == '2410.12345' else 'Vaswani, Alex'
        body = abstract_page(pid+'v1', 'Thu, 10 Oct 2024 15:00:00').replace('content="A"', f'content="{name}"')
        return catalog.Document(body, time.time(), 'live')

    monkeypatch.setattr(catalog, 'fetch_document', fetch)
    page = await catalog.discover('Ashish Vaswani', [], 'relevance', None, None, None, 2)
    assert [p.id for p in page.papers] == ['2410.12345v1']
    assert fields == ['author']


@pytest.mark.asyncio
async def test_exact_title_streams_before_slow_remaining_metadata(monkeypatch):
    shown = asyncio.Event()

    async def fetch(url, params=None, ttl=900):
        if '/api/query' in url:
            raise HTTPException(503, 'Atom unavailable')
        if '/search/' in url:
            return catalog.Document('''<h1>Showing 1–2 of 2 results</h1>
                <li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12345">arXiv</a></p><p class="title">Attention Is All You Need</p></li>
                <li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12346">arXiv</a></p><p class="title">Attention Is All You Need for Graphs</p></li>''', time.time(), 'live')
        if '12346' in url:
            await shown.wait()
        pid = url.rsplit('/',1)[-1]+'v1'
        return catalog.Document(abstract_page(pid,'Thu, 10 Oct 2024 15:00:00'),time.time(),'live')

    async def progress(event):
        if event['type'] == 'snapshot' and any(p['id'] == '2410.12345v1' for p in event.get('papers', [])):
            shown.set()

    monkeypatch.setattr(catalog,'fetch_document',fetch)
    result = await asyncio.wait_for(catalog.discover('Attention Is All You Need',[],'relevance',None,None,None,2,progress),1)
    assert shown.is_set()
    assert [p.id for p in result.papers] == ['2410.12345v1','2410.12346v1']


@pytest.mark.asyncio
async def test_atom_relevance_ranks_exact_title_first_and_avoids_spurious_author_filtering(monkeypatch):
    async def fetch(url, params=None, ttl=300):
        if '/api/query' in url:
            body = '''<feed xmlns="http://www.w3.org/2005/Atom"
            xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
            <opensearch:totalResults>2</opensearch:totalResults>
            <entry><id>http://arxiv.org/abs/2410.11111v1</id><title>Tangential Graph Survey</title>
            <summary>Mentions flash attention briefly.</summary><published>2024-10-10T00:00:00Z</published>
            <updated>2024-10-10T00:00:00Z</updated><author><name>Flash Attention</name></author>
            <category term="cs.LG"/><arxiv:primary_category term="cs.LG"/>
            <link href="https://arxiv.org/html/2410.11111v1"/></entry>
            <entry><id>http://arxiv.org/abs/2410.22222v1</id><title>Flash Attention</title>
            <summary>Fast exact attention kernel.</summary><published>2024-10-11T00:00:00Z</published>
            <updated>2024-10-11T00:00:00Z</updated><author><name>Tri Dao</name></author>
            <category term="cs.LG"/><arxiv:primary_category term="cs.LG"/>
            <link href="https://arxiv.org/html/2410.22222v1"/></entry></feed>'''
            return catalog.Document(body, time.time(), 'live')
        raise AssertionError(f'Unexpected fetch {url}')

    monkeypatch.setattr(catalog, 'fetch_document', fetch)
    page = await catalog.discover('Flash Attention', [], 'relevance', None, None, None, 12)
    assert [p.id for p in page.papers] == ['2410.22222v1', '2410.11111v1']


@pytest.mark.asyncio
async def test_stale_atom_prefers_fresh_official_html_before_showing_dated_warning(monkeypatch):
    """A failed Atom refresh must not mask an available, current official source."""
    atom_time = time.time() - 3600
    calls = []

    async def fetch(url, params=None, ttl=900):
        calls.append(url)
        if '/api/query' in url:
            return catalog.Document(feed([('2410.12345v1', 'cs.AI', '2024-10-10T15:00:00Z')], 1), atom_time, 'stale')
        if '/search/' in url:
            return catalog.Document('''<h1>Showing 1–1 of 1 results</h1>
              <li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2410.12346">arXiv</a></p></li>''', time.time(), 'live')
        pid = url.rsplit('/', 1)[-1]
        return catalog.Document(abstract_page(pid if 'v' in pid else pid+'v1', 'Thu, 10 Oct 2024 15:00:00'), time.time(), 'live')

    monkeypatch.setattr(catalog, 'fetch_document', fetch)
    page = await catalog.discover('graph', [], 'relevance', None, None, None, 1)
    assert page.cache_status != 'stale'
    assert [p.id for p in page.papers] == ['2410.12346v1']
    assert any('/search/' in url for url in calls)
    assert not any('previously fetched' in warning for warning in page.warnings)


@pytest.mark.asyncio
async def test_all_unavailable_sources_keep_dated_atom_results_and_timestamp(monkeypatch):
    stamp=time.time()-86400
    async def fetch(url, params=None, ttl=900):
        if '/api/query' in url:
            return catalog.Document(feed([('2410.12345v1','cs.AI','2024-10-10T15:00:00Z')],1),stamp,'stale')
        if '/search/' in url:
            raise HTTPException(503,'Source down')
        return catalog.Document(abstract_page('2410.12345v1','Thu, 10 Oct 2024 15:00:00'),time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    page=await catalog.discover('graph',[],'relevance',None,None,None,1)
    assert page.cache_status=='stale'
    assert page.fetched_at==datetime.fromtimestamp(stamp,timezone.utc).isoformat()
    assert [paper.id for paper in page.papers]==['2410.12345v1']
    assert any('previously fetched' in warning for warning in page.warnings)


@pytest.mark.asyncio
async def test_stale_atom_continuation_never_switches_to_html_offsets(monkeypatch):
    calls=[]
    async def fetch(url,params=None,ttl=900):
        calls.append(url)
        if '/api/query' in url:
            state='live' if params['start']==0 else 'stale'
            return catalog.Document(feed([('2410.12345v1','cs.AI','2024-10-10T15:00:00Z')],3),time.time()-1000,state)
        return catalog.Document(abstract_page('2410.12345v1','Thu, 10 Oct 2024 15:00:00'),time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    first=await catalog.discover('graph',[],'relevance',None,None,None,1)
    assert first.next_cursor
    second=await catalog.discover('graph',[],'relevance',None,None,first.next_cursor,1)
    assert second.cache_status=='stale'
    assert not any('/search/' in url for url in calls)


@pytest.mark.asyncio
async def test_relevance_first_page_does_not_wait_for_later_candidates_or_skip_them(monkeypatch):
    """Overfetch metadata for ranking, but verify only this page and pin the rest."""
    verified=[]
    ids=[f'2410.{12345+i}v1' for i in range(24)]
    async def fetch(url,params=None,ttl=900):
        if '/api/query' in url:
            return catalog.Document(feed([(pid,'cs.AI','2024-10-10T15:00:00Z') for pid in ids],24),time.time(),'live')
        identifier=url.rsplit('/',1)[-1]
        verified.append(identifier)
        if identifier not in ids[:2]:
            await asyncio.sleep(.2)
        return catalog.Document(abstract_page(identifier,'Thu, 10 Oct 2024 15:00:00'),time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    first=await asyncio.wait_for(catalog.discover('graph',[],'relevance',None,None,None,2),.1)
    assert [p.id for p in first.papers]==ids[:2]
    assert first.has_more and first.next_cursor
    assert verified==ids[:2]
    # Later pages consume the same pinned ranking; nothing is silently skipped.
    second=await catalog.discover('graph',[],'relevance',None,None,first.next_cursor,2)
    assert [p.id for p in second.papers]==ids[2:4]


@pytest.mark.asyncio
async def test_ranked_candidate_pages_visit_all_candidates_once_without_new_api_calls(monkeypatch):
    ids=[f'2410.{12345+i}v1' for i in range(24)]
    api_calls=[]
    async def fetch(url,params=None,ttl=900):
        if '/api/query' in url:
            api_calls.append(params['start'])
            return catalog.Document(feed([(pid,'cs.AI','2024-10-10T15:00:00Z') for pid in ids],24),time.time(),'live')
        return catalog.Document(abstract_page(url.rsplit('/',1)[-1],'Thu, 10 Oct 2024 15:00:00'),time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    seen=[];cursor=None
    for _ in range(12):
        page=await catalog.discover('graph',[],'relevance',None,None,cursor,2)
        seen.extend(p.id for p in page.papers)
        cursor=page.next_cursor
    assert seen==ids
    assert cursor is None
    assert api_calls==[0]


@pytest.mark.asyncio
async def test_verification_deadline_cancels_waiting_source_jobs(monkeypatch):
    from types import SimpleNamespace
    from backend.app.retrieval.arxiv_gateway import gateway
    policy=gateway().policy()
    monkeypatch.setattr(type(gateway()),'policy',lambda self:SimpleNamespace(**{**policy.model_dump(),'search_timeout_seconds':.02}))
    cancelled=asyncio.Event()
    async def never_finishes(*args,**kwargs):
        try:await asyncio.Future()
        finally:cancelled.set()
    monkeypatch.setattr(catalog,'_discover_uncached',never_finishes)
    with pytest.raises(HTTPException) as error:
        await asyncio.wait_for(catalog.discover('graph',[],'relevance',None,None,None,2),.2)
    assert error.value.status_code==503
    assert 'verification took too long' in error.value.detail
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_verified_exact_title_outside_broad_api_window_is_ranked_first(monkeypatch):
    original=catalog.CatalogPaper(id='1706.03762v7',title='Attention Is All You Need',authors=['Ashish Vaswani'],
        abstract='Original Transformer paper',published='2017-06-12T00:00:00Z',categories=['cs.CL'],primary_category='cs.CL',
        html_url='https://arxiv.org/html/1706.03762v7',abstract_url='https://arxiv.org/abs/1706.03762v7')
    catalog._cache_write('paper:'+original.id,original.model_dump_json())
    calls=[]
    async def fetch(url,params=None,ttl=900):
        calls.append(url)
        if '/api/query' in url:
            body=feed([('2410.12345v1','cs.AI','2024-10-10T15:00:00Z')],1).replace('A real title','Tool Attention Is All You Need')
            return catalog.Document(body,time.time(),'live')
        return catalog.Document(abstract_page('2410.12345v1','Thu, 10 Oct 2024 15:00:00'),time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    page=await catalog.discover('Attention Is All You Need',[],'relevance',None,None,None,6)
    assert page.papers[0].id==original.id
    assert len([url for url in calls if '/api/query' in url])==1


@pytest.mark.asyncio
async def test_uncached_exact_title_uses_bounded_title_field_lookup(monkeypatch):
    seen=[]
    async def fetch(url,params=None,ttl=900):
        if '/api/query' in url:
            seen.append(params['search_query'])
            exact=' AND ti:"' in params['search_query'] and ' OR ' not in params['search_query'].split('submittedDate:',1)[1]
            identifier='2410.12346v1' if exact else '2410.12345v1'
            body=feed([(identifier,'cs.AI','2024-10-10T15:00:00Z')],1).replace('A real title','A Precise Full Paper Title' if exact else 'Related paper title')
            return catalog.Document(body,time.time(),'live')
        return catalog.Document(abstract_page(url.rsplit('/',1)[-1],'Thu, 10 Oct 2024 15:00:00'),time.time(),'live')
    monkeypatch.setattr(catalog,'fetch_document',fetch)
    page=await catalog.discover('A Precise Full Paper Title',[],'relevance',None,None,None,6)
    assert page.papers[0].id=='2410.12346v1'
    assert any(' AND ti:"A Precise Full Paper Title"' in query for query in seen)


@pytest.mark.asyncio
async def test_source_outage_keeps_verified_exact_title_with_explicit_scope_warning(monkeypatch):
    original=catalog.CatalogPaper(id='1706.03762v7',title='Attention Is All You Need',authors=['Ashish Vaswani'],
        abstract='Original Transformer paper',published='2017-06-12T00:00:00Z',categories=['cs.CL'],primary_category='cs.CL',
        html_url='https://arxiv.org/html/1706.03762v7',abstract_url='https://arxiv.org/abs/1706.03762v7')
    catalog._cache_write('paper:'+original.id,original.model_dump_json())
    async def unavailable(*args,**kwargs):raise HTTPException(503,'Source unavailable')
    monkeypatch.setattr(catalog,'_discover_uncached',unavailable)
    page=await catalog.discover(original.title,[],'relevance',None,None,None,6)
    assert [paper.id for paper in page.papers]==[original.id]
    assert page.cache_status=='cached' and page.total_candidates is None
    assert any('exact-title cache matches only' in warning for warning in page.warnings)
    # A cached exact title cannot bypass the user's category or date filter.
    with pytest.raises(HTTPException):
        await catalog.discover(original.title,['cs.CV'],'relevance',None,None,None,6)
