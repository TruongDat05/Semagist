"""The real SQLite queue coordinates independent gateway instances, not just one asyncio lock."""
import asyncio
import time

from fastapi import HTTPException
import pytest

from backend.app.retrieval import arxiv_gateway as transport


@pytest.mark.asyncio
async def test_global_api_rate_and_single_connection_across_instances(tmp_path, monkeypatch):
    monkeypatch.setattr(transport, 'API_INTERVAL', .04)
    first = transport.ArxivGateway(tmp_path/'gateway.db')
    second = transport.ArxivGateway(tmp_path/'gateway.db')
    starts, active = [], 0
    async def request(gateway):
        nonlocal active
        async with gateway.slot('https://export.arxiv.org/api/query'):
            starts.append(time.time())
            active += 1
            assert active == 1
            await asyncio.sleep(.02)
            active -= 1
    await asyncio.gather(request(first), request(second), request(first))
    assert all(b-a >= .038 for a,b in zip(starts,starts[1:]))
    assert first.snapshot()['queue_length'] == 0


@pytest.mark.asyncio
async def test_circuit_survives_new_instance_and_search_failure_does_not_block_reader(tmp_path):
    first = transport.ArxivGateway(tmp_path/'gateway.db')
    first.response('https://arxiv.org/search/advanced', 429, 180)
    second = transport.ArxivGateway(tmp_path/'gateway.db')
    with pytest.raises(HTTPException) as error:
        async with second.slot('https://arxiv.org/search/'):
            pytest.fail('An open circuit must not send an HTTP request')
    assert int(error.value.headers['Retry-After']) >= 178
    async with second.slot('https://arxiv.org/abs/2410.12345'):
        pass
    assert second.snapshot()['http_statuses']['429'] == 1
    assert second.snapshot()['queue_length'] == 0


@pytest.mark.asyncio
async def test_cancelled_queue_ticket_does_not_block_following_request(tmp_path):
    gateway = transport.ArxivGateway(tmp_path/'gateway.db')
    async with gateway.slot('https://export.arxiv.org/api/query'):
        async def waiter():
            async with gateway.slot('https://export.arxiv.org/api/query'):
                pytest.fail('Lease already occupied')
        task = asyncio.create_task(waiter())
        await asyncio.sleep(.03)
        assert gateway.snapshot()['queue_length'] == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert gateway.snapshot()['queue_length'] == 0
    async with gateway.slot('https://export.arxiv.org/api/query'):
        pass


@pytest.mark.asyncio
async def test_queue_capacity_and_expired_lease_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(transport, 'QUEUE_LIMIT', 1)
    gateway = transport.ArxivGateway(tmp_path/'gateway.db')
    async with gateway.slot('https://export.arxiv.org/api/query'):
        async def waiter():
            async with gateway.slot('https://export.arxiv.org/api/query'):
                pass
        task = asyncio.create_task(waiter())
        await asyncio.sleep(.03)
        with pytest.raises(HTTPException) as error:
            async with gateway.slot('https://export.arxiv.org/api/query'):
                pass
        assert error.value.status_code == 503
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
    with gateway.db() as conn:
        conn.execute("UPDATE gate SET lease='dead-worker',lease_until=?,next_at=0",(time.time()-1,))
    async with gateway.slot('https://export.arxiv.org/api/query'):
        pass
    assert gateway.snapshot()['queue_rejected'] == 1


def test_shared_metadata_canonicalization_and_stale_writer_protection(tmp_path):
    first, second = (transport.ArxivGateway(tmp_path/'gateway.db') for _ in range(2))
    url='https://export.arxiv.org/api/query?start=0&search_query=graph'
    first.store(url,'verified-source',100)
    second.store(url,'older-source',90)
    assert second.cached('https://export.arxiv.org/api/query?search_query=graph&start=0') == {'payload':'verified-source','fetched_at':100}
    assert second.cached('https://arxiv.org/html/2410.12345v1') is None


@pytest.mark.asyncio
async def test_transient_errors_allow_bounded_retry_before_circuit_opens(tmp_path):
    gateway=transport.ArxivGateway(tmp_path/'gateway.db')
    url='https://export.arxiv.org/api/query'
    gateway.response(url,503)
    async with gateway.slot(url):
        pass
    gateway.response(url,503)
    gateway.response(url,503)
    with pytest.raises(HTTPException):
        async with gateway.slot(url):
            pass


def test_admin_telemetry_returns_counters_without_urls_or_account_data():
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.core.security import require_admin
    from backend.app.retrieval.arxiv_gateway import gateway
    url='https://export.arxiv.org/api/query?search_query=private-search-string'
    gateway().response(url,429)
    gateway().count(url,'cache_hit')
    app.dependency_overrides[require_admin]=lambda: {'account_id':'fixture-admin'}
    try:
        with TestClient(app) as client:
            response=client.get('/api/v1/admin/operations/arxiv')
        assert response.status_code==200
        assert response.json()['requests']==1
        assert response.json()['http_statuses']=={'429':1}
        assert response.json()['cache_hit_rate']==1
        assert 'private-search-string' not in response.text
        assert 'account_id' not in response.text
    finally:
        app.dependency_overrides.pop(require_admin,None)


def test_shared_policy_persists_and_rejects_api_rates_above_source_allowance(tmp_path):
    from pydantic import ValidationError
    first=transport.ArxivGateway(tmp_path/'gateway.db')
    configured=transport.ArxivPolicy(queue_limit=12,queue_timeout_seconds=4,search_timeout_seconds=12)
    first.configure(configured)
    second=transport.ArxivGateway(tmp_path/'gateway.db')
    assert second.policy()==configured
    assert second.snapshot()['queue_limit_per_scope']==12
    with pytest.raises(ValidationError):
        transport.ArxivPolicy(api_interval_seconds=2.9)
    with pytest.raises(ValidationError):
        transport.ArxivPolicy(queue_limit=10000)


def test_admin_policy_endpoint_validates_before_saving_and_audits_changes():
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.core.security import require_admin
    from backend.app.core.db import get_connection
    app.dependency_overrides[require_admin]=lambda:{'account_id':'fixture-admin'}
    try:
        with TestClient(app) as client:
            bad=client.put('/api/v1/admin/operations/arxiv',json={'api_interval_seconds':1})
            assert bad.status_code==422
            response=client.put('/api/v1/admin/operations/arxiv',json=transport.ArxivPolicy(queue_limit=12).model_dump())
        assert response.status_code==200
        assert response.json()['policy']['queue_limit']==12
        assert get_connection().execute("SELECT COUNT(*) FROM admin_audit_logs WHERE action='update_arxiv_policy'").fetchone()[0]==1
    finally:
        app.dependency_overrides.pop(require_admin,None)
