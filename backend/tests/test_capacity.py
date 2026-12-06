"""Capacity checks use isolated SQLite, synthetic AI, and loopback HTTP only."""
import asyncio
import time

import httpx
import pytest


def configure_100(monkeypatch):
    from backend.app.core.config import get_settings
    monkeypatch.setenv('SEMAGIST_MAX_ACTIVE_RUNS', '100')
    monkeypatch.setenv('SEMAGIST_MAX_RUNS_PER_USER', '10')
    monkeypatch.setenv('SEMAGIST_MAX_SSE_PER_USER', '16')
    get_settings.cache_clear()


def seed_paper(owner):
    from backend.app.cache.paper_store import store_paper_and_chunks
    from backend.app.core.schemas import PaperIngestRequest, ParagraphInput, SectionInput
    from backend.app.retrieval.chunking import chunk_paper
    paper = PaperIngestRequest(title='Attention Is All You Need', arxiv_id='1706.03762', version='v7',
        canonical_url='https://arxiv.org/html/1706.03762v7',
        sections=[SectionInput(id='S1', heading='Method', path='Method', order=0)],
        paragraphs=[ParagraphInput(id='S1.p1', section_id='S1', section_path='Method', order=0,
            text='The Transformer uses self-attention to compute a representation of the input sequence. Attention computes weighted sums of values using queries and keys.')])
    paper_id = 'paper_' + owner
    store_paper_and_chunks(paper_id, owner, paper, 'hash_' + owner, chunk_paper(paper.paragraphs, paper_id=paper_id))
    return paper_id


@pytest.mark.asyncio
async def test_100_real_workers_and_streams_overlap_with_controlled_overflow(monkeypatch):
    """Exercise HTTP admission -> actual worker/pipeline -> durable results, not queued jobs."""
    from backend.app.agent import runs, scope
    from backend.app.core.db import get_connection
    from backend.app.core.limits import get_remaining_quotas
    from backend.app.core.runtime import runtime_policy
    from backend.app.main import app
    configure_100(monkeypatch)
    assert runtime_policy()['max_active_runs'] == 100
    assert runtime_policy()['max_runs_per_user'] == 10
    owners = [f'capacity_{i}' for i in range(100)]
    papers = [seed_paper(owner) for owner in owners]
    all_started, release = asyncio.Event(), asyncio.Event()
    original = scope.plan_research
    concurrent = peak = 0

    async def slow_scope(*args, **kwargs):
        nonlocal concurrent, peak
        concurrent += 1
        peak = max(peak, concurrent)
        if concurrent == 100:
            all_started.set()
        try:
            await release.wait()
            return await original(*args, **kwargs)
        finally:
            concurrent -= 1

    monkeypatch.setattr(scope, 'plan_research', slow_scope)
    streams = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        payloads = [{'request_id': 'load_' + owner, 'paper_id': paper, 'question': 'How does self-attention work?',
                     'deep_research': i % 2 == 1, 'external_search': 'off'}
                    for i, (owner, paper) in enumerate(zip(owners, papers))]
        try:
            started = await asyncio.gather(*(client.post('/api/v1/agent/runs', json=payload,
                headers={'Authorization': 'Bearer ' + owner}) for owner, payload in zip(owners, payloads)))
            assert [r.status_code for r in started] == [202] * 100
            await asyncio.wait_for(all_started.wait(), timeout=15)
            assert peak == 100
            assert get_connection().execute("SELECT COUNT(*) FROM runs WHERE status='running'").fetchone()[0] == 100
            assert len([t for t in runs._active_run_tasks.values() if not t.done()]) == 100
            before = get_remaining_quotas(owners[0])['agent_turns']
            rejected = await client.post('/api/v1/agent/runs', json={**payloads[0], 'request_id': 'overflow'},
                                        headers={'Authorization': 'Bearer ' + owners[0]})
            assert rejected.status_code == 429 and rejected.headers['retry-after'] == '5'
            assert get_remaining_quotas(owners[0])['agent_turns'] == before
            duplicate = await client.post('/api/v1/agent/runs', json=payloads[0],
                                         headers={'Authorization': 'Bearer ' + owners[0]})
            assert duplicate.status_code == 202
            assert duplicate.json()['run_id'] == started[0].json()['run_id']
            for owner, response in zip(owners, started):
                streams.append(asyncio.create_task(client.get('/api/v1/agent/runs/' + response.json()['run_id'] + '/events',
                    headers={'Authorization': 'Bearer ' + owner})))
            async with asyncio.timeout(10):
                while sum(map(len, runs._run_event_listeners.values())) < 100:
                    await asyncio.sleep(0.01)
            t0 = time.monotonic()
            assert (await client.get('/api/v1/health')).status_code == 200
            assert time.monotonic() - t0 < 2
            # Existing owner isolation still holds at full capacity.
            other = await client.get('/api/v1/agent/runs/' + started[0].json()['run_id'],
                                     headers={'Authorization': 'Bearer ' + owners[1]})
            assert other.status_code == 404
            tasks = list(runs._active_run_tasks.values())
            release.set()
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=45)
            responses = await asyncio.wait_for(asyncio.gather(*streams), timeout=15)
            assert all(r.status_code == 200 and '"type": "done"' in r.text for r in responses)
            statuses = list(get_connection().execute('SELECT status,COUNT(*) FROM runs GROUP BY status'))
            assert sum(count for state, count in statuses if state in {'completed', 'partial', 'evidence_only'}) == 100, statuses
            assert not runs._active_run_tasks
            assert not runs._run_event_listeners
            assert not get_connection().execute('PRAGMA foreign_key_check').fetchall()
            assert get_connection().execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        finally:
            release.set()
            for task in streams:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*streams, return_exceptions=True)
            await runs.shutdown_runs()


@pytest.mark.asyncio
async def test_provider_pool_opens_100_real_loopback_connections(monkeypatch):
    """A real TCP barrier catches the old 32-connection bottleneck; no paid API."""
    import _socket
    import socket
    from backend.app.providers import client as provider
    from backend.app.core.config import get_settings
    monkeypatch.setenv('PROVIDER_MAX_CONNECTIONS', '256')
    monkeypatch.setenv('PROVIDER_MAX_KEEPALIVE_CONNECTIONS', '128')
    get_settings.cache_clear()

    def only_loopback(sock, address):
        assert address[0] == '127.0.0.1', 'Capacity test must stay on loopback'
        return _socket.socket.connect(sock, address)

    monkeypatch.setattr(socket.socket, 'connect', only_loopback)
    arrived, release = asyncio.Event(), asyncio.Event()
    requests = active = peak = 0
    handlers = set()

    async def handle(reader, writer):
        nonlocal requests, active, peak
        task = asyncio.current_task()
        handlers.add(task)
        try:
            await reader.readuntil(b'\r\n\r\n')
            requests += 1
            active += 1
            peak = max(peak, active)
            if requests == 100:
                arrived.set()
            await release.wait()
            writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok')
            await writer.drain()
        finally:
            active -= 1
            writer.close()
            await writer.wait_closed()
            handlers.discard(task)

    server = await asyncio.start_server(handle, '127.0.0.1', 0, backlog=256)
    url = f'http://127.0.0.1:{server.sockets[0].getsockname()[1]}/'
    calls = []
    try:
        async with provider._provider_http_client(10) as client:
            calls = [asyncio.create_task(client.get(url, timeout=httpx.Timeout(10, pool=3))) for _ in range(100)]
            await asyncio.wait_for(arrived.wait(), timeout=5)
            assert peak == 100
            release.set()
            results = await asyncio.gather(*calls)
            assert all(r.status_code == 200 for r in results)
    finally:
        release.set()
        for task in calls:
            if not task.done():
                task.cancel()
        await asyncio.gather(*calls, return_exceptions=True)
        server.close()
        await server.wait_closed()
        await asyncio.gather(*list(handlers), return_exceptions=True)
        await provider.close_provider_clients()


@pytest.mark.asyncio
async def test_memory_pressure_rejects_before_consuming_quota_and_idempotency_still_works(monkeypatch):
    from backend.app.agent import runs, scope
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.core import capacity
    from backend.app.core.limits import get_remaining_quotas
    configure_100(monkeypatch)
    paper = seed_paper('pressure')
    release = asyncio.Event()
    async def wait(*args, **kwargs):
        await release.wait()
        return scope.ResearchPlan(scope='paper')
    monkeypatch.setattr(scope, 'plan_research', wait)
    request = AgentRunRequest(request_id='pressure_1', paper_id=paper, question='How does attention work?')
    result = await runs.create_or_get_run(request, 'pressure')
    try:
        remaining = get_remaining_quotas('pressure')['agent_turns']
        monkeypatch.setattr(capacity, 'available_memory_bytes', lambda: 0)
        duplicate = await runs.create_or_get_run(request, 'pressure')
        assert duplicate[0].run_id == result[0].run_id
        with pytest.raises(Exception) as rejected:
            await runs.create_or_get_run(request.model_copy(update={'request_id': 'pressure_2'}), 'pressure')
        assert rejected.value.status_code == 503
        assert get_remaining_quotas('pressure')['agent_turns'] == remaining
    finally:
        await runs.shutdown_runs()


@pytest.mark.asyncio
async def test_early_body_limit_includes_chunked_requests():
    from backend.app.core.capacity import RequestCapacity
    from starlette.responses import Response
    called = []
    async def downstream(scope, receive, send):
        called.append(True)
        await Response('ok')(scope, receive, send)
    guard = RequestCapacity(downstream)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=guard), base_url='http://test') as client:
        bad_length = await client.post('/', content=b'x', headers={'Content-Length': str(4 * 1024**2)})
        async def chunks():
            for _ in range(4):
                yield b'x' * 1024**2
        chunked = await client.post('/', content=chunks())
        assert bad_length.status_code == chunked.status_code == 413
        assert not called
        assert (await client.get('/api/v1/health')).status_code == 200
    assert guard.active == 0


@pytest.mark.asyncio
async def test_http_capacity_preserves_health_and_cancel():
    from backend.app.core.capacity import RequestCapacity
    from backend.app.core.config import get_settings
    from starlette.responses import Response
    async def downstream(scope, receive, send):
        await Response('ok')(scope, receive, send)
    guard = RequestCapacity(downstream)
    guard.active = get_settings().capacity.max_http_requests
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=guard), base_url='http://test') as client:
        assert (await client.get('/api/v1/health')).status_code == 200
        rejected = await client.get('/api/v1/papers/example/status')
        assert rejected.status_code == 503 and rejected.headers['retry-after'] == '2'
        assert (await client.post('/api/v1/agent/runs/example/cancel')).status_code == 200
    assert guard.active == get_settings().capacity.max_http_requests


def test_runtime_overrides_cannot_be_silently_changed_in_admin(monkeypatch):
    from backend.app.routes.operations import OperationsInput, update_operations
    from fastapi import HTTPException
    from backend.app.core.runtime import runtime_policy
    configure_100(monkeypatch)
    with pytest.raises(HTTPException) as rejected:
        update_operations(OperationsInput(runtime={'max_active_runs': 8}), {'account_id': 'admin'})
    assert rejected.value.status_code == 409
    assert runtime_policy()['max_active_runs'] == 100


def test_admin_roundtrip_preserves_saved_policy_under_environment_override(monkeypatch):
    import json
    from backend.app.core.config import get_settings
    from backend.app.core.db import get_connection
    from backend.app.core.runtime import runtime_policy
    from backend.app.routes.operations import OperationsInput, update_operations
    configure_100(monkeypatch)
    update_operations(OperationsInput(runtime={'max_active_runs': 100, 'max_runs_per_user': 10,
                                              'max_sse_per_user': 16, 'sse_queue_size': 64}),
                      {'account_id': 'fixture_admin'})
    stored = json.loads(get_connection().execute('SELECT value FROM runtime_settings WHERE id=1').fetchone()[0])
    assert stored['max_active_runs'] == 8
    assert stored['max_runs_per_user'] == 2
    assert stored['max_sse_per_user'] == 4
    assert stored['sse_queue_size'] == 64
    for key in ('SEMAGIST_MAX_ACTIVE_RUNS', 'SEMAGIST_MAX_RUNS_PER_USER', 'SEMAGIST_MAX_SSE_PER_USER'):
        monkeypatch.setenv(key, '')
    get_settings.cache_clear()
    assert runtime_policy()['max_active_runs'] == 8


def test_capacity_config_rejects_bad_defaults(monkeypatch):
    from backend.app.core.config import CapacityConfig
    from pydantic import ValidationError
    monkeypatch.setenv('SEMAGIST_MAX_ACTIVE_RUNS', '0')
    with pytest.raises(ValidationError):
        CapacityConfig()


def test_admin_can_save_512_active_runs_without_changing_other_limits(monkeypatch):
    import json
    from pydantic import ValidationError
    from backend.app.core.config import CapacityConfig
    from backend.app.core.db import get_connection
    from backend.app.core.runtime import runtime_policy
    from backend.app.routes.operations import OperationsInput, update_operations

    update_operations(OperationsInput(runtime={'max_active_runs': 512}), {'account_id': 'fixture_admin'})
    saved = json.loads(get_connection().execute('SELECT value FROM runtime_settings WHERE id=1').fetchone()[0])
    assert saved['max_active_runs'] == runtime_policy()['max_active_runs'] == 512
    assert saved['max_runs_per_user'] == 2
    assert saved['max_sse_per_user'] == 4
    for value in (0, 513):
        with pytest.raises(ValidationError):
            OperationsInput(runtime={'max_active_runs': value})
    for field in ('max_runs_per_user', 'max_sse_per_user'):
        assert getattr(OperationsInput(runtime={field: 32}).runtime, field) == 32
        with pytest.raises(ValidationError):
            OperationsInput(runtime={field: 33})

    monkeypatch.setenv('SEMAGIST_MAX_ACTIVE_RUNS', '512')
    assert CapacityConfig().max_active_runs == 512
    monkeypatch.setenv('SEMAGIST_MAX_ACTIVE_RUNS', '513')
    with pytest.raises(ValidationError):
        CapacityConfig()


@pytest.mark.asyncio
async def test_slow_request_body_releases_http_slot():
    from backend.app.core.capacity import RequestCapacity
    called = []
    async def downstream(scope, receive, send):
        called.append(True)
    guard = RequestCapacity(downstream)
    guard.body_timeout_seconds = 0.01
    messages = []
    async def receive():
        await asyncio.Event().wait()
    async def send(message):
        messages.append(message)
    await guard({'type': 'http', 'method': 'POST', 'path': '/api/v1/agent/runs', 'headers': []}, receive, send)
    assert messages[0]['status'] == 408
    assert guard.active == 0 and not called


def test_container_memory_limit_is_respected(monkeypatch):
    from backend.app.core import capacity
    from pathlib import Path
    from types import SimpleNamespace
    real_read = Path.read_text
    def read(path, *args, **kwargs):
        if str(path) == '/sys/fs/cgroup/memory.max':
            return '1073741824'
        if str(path) == '/sys/fs/cgroup/memory.current':
            return '805306368'
        if str(path) == '/proc/self/cgroup':
            return '0::/'
        if str(path).startswith('/sys/fs/cgroup'):
            raise FileNotFoundError(path)
        return real_read(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    monkeypatch.setattr(capacity.psutil, 'virtual_memory', lambda: SimpleNamespace(available=16 * 1024**3))
    assert capacity.available_memory_bytes() == 256 * 1024**2


def test_production_lock_prevents_two_workers_and_releases(monkeypatch):
    from backend.app.core.config import get_settings
    from backend.app.core.capacity import single_node_lock
    monkeypatch.setenv('APP_ENVIRONMENT', 'production')
    monkeypatch.setenv('AUTH_REQUIRED', 'true')
    monkeypatch.setenv('AUTH_PUBLIC_BASE_URL', 'https://semagist.example.org')
    monkeypatch.setenv('AUTH_FRONTEND_URL', 'https://semagist.example.org')
    monkeypatch.setenv('AUTH_REDIRECT_URIS', 'https://semagist.example.org/')
    get_settings.cache_clear()
    with single_node_lock():
        with pytest.raises(RuntimeError, match='one worker'):
            with single_node_lock():
                pass
    with single_node_lock():
        pass


@pytest.mark.asyncio
async def test_disk_pressure_rejects_before_new_index_quota(monkeypatch):
    from backend.app.core import capacity
    from backend.app.core.schemas import PaperIngestRequest, ParagraphInput, SectionInput
    from backend.app.core.limits import get_remaining_quotas
    from backend.app.ingest import ingest_paper
    from fastapi import HTTPException
    from types import SimpleNamespace
    request = PaperIngestRequest(title='New paper', arxiv_id='2401.99999', version='v1',
        canonical_url='https://arxiv.org/html/2401.99999v1',
        sections=[SectionInput(id='S1', heading='Method', path='Method', order=0)],
        paragraphs=[ParagraphInput(id='S1.p1', section_id='S1', section_path='Method', order=0, text='A new paper.')])
    remaining = get_remaining_quotas('disk_pressure')['new_indexes']
    monkeypatch.setattr(capacity.psutil, 'disk_usage', lambda path: SimpleNamespace(free=0))
    with pytest.raises(HTTPException) as rejected:
        await ingest_paper(request, 'disk_pressure')
    assert rejected.value.status_code == 503
    assert get_remaining_quotas('disk_pressure')['new_indexes'] == remaining


def test_global_sse_limit_is_bounded_and_recovers():
    from backend.app.agent import runs
    from backend.app.core.config import get_settings
    from fastapi import HTTPException
    listeners = []
    try:
        for i in range(get_settings().capacity.max_sse_connections):
            queue, _ = runs.register_run_listener(f'sse_{i}', 'run')
            listeners.append((f'sse_{i}', queue))
        with pytest.raises(HTTPException) as rejected:
            runs.register_run_listener('overflow', 'run')
        assert rejected.value.status_code == 503
        owner, queue = listeners.pop()
        runs.unregister_run_listener(owner, 'run', queue)
        queue, _ = runs.register_run_listener('replacement', 'run')
        listeners.append(('replacement', queue))
    finally:
        for owner, queue in listeners:
            runs.unregister_run_listener(owner, 'run', queue)


@pytest.mark.asyncio
async def test_ten_per_user_and_cancel_releases_capacity(monkeypatch):
    from backend.app.agent import runs, scope
    from backend.app.agent.schemas import AgentRunRequest
    from backend.app.core.limits import get_remaining_quotas
    from fastapi import HTTPException
    monkeypatch.setenv('DAILY_AGENT_TURNS', '100')
    configure_100(monkeypatch)
    paper = seed_paper('ten_runs')
    async def wait(*args, **kwargs):
        await asyncio.Event().wait()
    monkeypatch.setattr(scope, 'plan_research', wait)
    def request(i):
        return AgentRunRequest(request_id=f'ten_{i}', paper_id=paper, question='How does attention work?')
    try:
        accepted = await asyncio.gather(*(runs.create_or_get_run(request(i), 'ten_runs') for i in range(10)))
        assert len(accepted) == 10
        assert get_remaining_quotas('ten_runs')['agent_turns'] == 90
        with pytest.raises(HTTPException) as rejected:
            await runs.create_or_get_run(request(10), 'ten_runs')
        assert rejected.value.status_code == 429
        assert get_remaining_quotas('ten_runs')['agent_turns'] == 90
        key = ('ten_runs', accepted[0][0].run_id)
        task = runs._active_run_tasks[key]
        assert runs.cancel_run(key[1], key[0]).status.value == 'cancelled'
        await asyncio.gather(task, return_exceptions=True)
        replacement, is_new, conflict = await runs.create_or_get_run(request(11), 'ten_runs')
        assert is_new and not conflict and replacement.run_id != key[1]
        assert get_remaining_quotas('ten_runs')['agent_turns'] == 89
    finally:
        await runs.shutdown_runs()
