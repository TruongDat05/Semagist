"""Real async stream contracts and cancellation/coalescing, no network sockets."""
import asyncio
import json
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import catalog
from backend.app.main import app
from backend.app.routes import catalog as routes


@pytest.mark.asyncio
async def test_identical_source_fetches_share_work_without_sharing_cancellation(monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0
    async def source(*args):
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return catalog.Document('source', time.time(), 'live')
    monkeypatch.setattr(catalog, '_fetch_document', source)
    first = asyncio.create_task(catalog.fetch_document('https://arxiv.org/abs/2410.12345'))
    await entered.wait()
    second = asyncio.create_task(catalog.fetch_document('https://arxiv.org/abs/2410.12345'))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert (await second).body == 'source'
    assert calls == 1 and not catalog._INFLIGHT


@pytest.mark.asyncio
async def test_last_cancelled_consumer_cleans_up_source_task(monkeypatch):
    entered, cleaned = asyncio.Event(), asyncio.Event()
    async def source(*args):
        entered.set()
        try:
            await asyncio.Future()
        finally:
            cleaned.set()
    monkeypatch.setattr(catalog, '_fetch_document', source)
    task = asyncio.create_task(catalog.fetch_document('https://arxiv.org/abs/2410.12345'))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cleaned.is_set() and not catalog._INFLIGHT


@pytest.mark.parametrize('identity', ['', '2410.54321'])
def test_abstract_identity_is_required_even_with_a_plausible_html_link(identity):
    body = f'<meta name="citation_arxiv_id" content="{identity}"><a href="/html/2410.12345v2">HTML</a>'
    with pytest.raises(HTTPException):
        catalog.abstract_html_link(body, '2410.12345v2')


def test_stream_exposes_progress_and_explicit_source_failure(monkeypatch):
    async def discover(*args, progress):
        await progress({'type': 'progress', 'checked': 1, 'total': 4, 'message': 'Checked 1 of 4'})
        raise HTTPException(503, 'arXiv unavailable')
    monkeypatch.setattr(routes, 'discover', discover)
    with TestClient(app) as client:
        response = client.get('/api/v1/catalog/papers?stream=true')
    assert response.headers['content-type'].startswith('application/x-ndjson')
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[0]['phase'] == 'queued'
    assert events[1]['checked'] == 1
    assert events[-1] == {'type': 'error', 'status': 503, 'detail': 'arXiv unavailable'}
    assert not any(event['type'] == 'result' for event in events)


def test_cors_allows_local_workspace_and_blocks_unlisted_websites():
    with TestClient(app) as client:
        for origin, allowed in [('http://127.0.0.1:5173', True),
                                ('https://unlisted.example', False),
                                ('chrome-extension://' + 'a' * 32, True)]:
            response = client.options('/api/v1/catalog/papers', headers={
                'Origin': origin, 'Access-Control-Request-Method': 'GET',
                'Access-Control-Request-Headers': 'authorization'})
            assert (response.headers.get('access-control-allow-origin') == origin) is allowed
            assert response.headers.get('access-control-allow-credentials') != 'true'


@pytest.mark.asyncio
async def test_shared_fetch_keeps_owner_connection_open_for_surviving_consumer(monkeypatch):
    from backend.app.core import http
    entered, release = asyncio.Event(), asyncio.Event()
    clients = []
    class Client:
        def __init__(self, **kw):
            self.closed = False
            clients.append(self)
        async def __aenter__(self): return self
        async def __aexit__(self, *args): self.closed = True
    async def source(*args):
        async with http.http_session() as client:
            entered.set()
            await release.wait()
            assert not client.closed
            return catalog.Document('verified source', time.time(), 'live')
    monkeypatch.setattr(http.httpx, 'AsyncClient', Client)
    monkeypatch.setattr(catalog, '_fetch_document', source)
    @http.pooled_http
    async def consumer():
        return await catalog.fetch_document('https://arxiv.org/abs/2410.12345')
    owner = asyncio.create_task(consumer())
    await entered.wait()
    survivor = asyncio.create_task(consumer())
    await asyncio.sleep(0)
    owner.cancel()
    with pytest.raises(asyncio.CancelledError): await owner
    assert not clients[0].closed
    release.set()
    assert (await survivor).body == 'verified source'
    assert len(clients) == 1 and clients[0].closed
