"""Deployment regressions: proxy boundaries, private errors and durable checkout."""
import asyncio
import sqlite3

import httpx
import pytest
from fastapi import HTTPException

from backend.app import payments
from backend.app.core.config import Settings, get_settings
from backend.app.core.db import backup_database, get_connection
from backend.app.main import app
from backend.tests.test_payos_payments import payment_env, _create_verified_user


def beta(monkeypatch):
    for key, value in {
        'APP_ENVIRONMENT': 'beta', 'AUTH_REQUIRED': 'true',
        'AUTH_PUBLIC_BASE_URL': 'https://beta.example.test',
        'AUTH_FRONTEND_URL': 'https://beta.example.test',
        'AUTH_REDIRECT_URIS': 'https://beta.example.test/',
        'CORS_ALLOWED_ORIGINS': 'https://beta.example.test',
    }.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    return get_settings()


@pytest.mark.parametrize('field,value', [
    ('trusted_hosts', ['*']), ('trusted_proxies', ['0.0.0.0/0']),
    ('cors_allowed_origins', ['https://beta.example.test/path']),
    ('auth_public_base_url', 'https://beta.example.test/?secret=value'),
    ('db_path', 'semagist.db'), ('db_path', ':memory:'),
])
def test_public_settings_reject_unsafe_configuration(monkeypatch, field, value):
    settings = beta(monkeypatch).model_dump()
    settings[field] = value
    with pytest.raises(ValueError):
        Settings(**settings)


@pytest.mark.asyncio
async def test_beta_origin_and_proxy_redirects(monkeypatch):
    beta(monkeypatch)
    transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 1234))
    async with httpx.AsyncClient(transport=transport, base_url='http://beta.example.test') as client:
        blocked = await client.post('/api/v1/auth/login', headers={'Origin': 'https://evil.example'}, json={})
        assert blocked.status_code == 403
        assert blocked.headers['cloudflare-cdn-cache-control'] == 'no-store'
        bad_host = await client.get('/api/v1/health', headers={'Host': 'evil.example'})
        assert bad_host.status_code == 400
        assert 'no-store' in bad_host.headers['cache-control']
        oversized = await client.post('/api/v1/auth/login', content=b'{}', headers={'Content-Length': str(4 * 1024 * 1024)})
        assert oversized.status_code == 413
        assert 'no-store' in oversized.headers['cache-control']
    # Check the URL scheme at the routing boundary, without the SPA catch-all.
    from fastapi import FastAPI
    from backend.app.main import AuthenticationHeaders
    probe = FastAPI()
    probe.add_middleware(AuthenticationHeaders)
    @probe.get('/probe')
    def endpoint():
        return {'ok': True}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=probe, client=('127.0.0.1', 1234)), base_url='http://beta.example.test') as client:
        redirected = await client.get('/probe/', headers={'X-Forwarded-Proto': 'https'})
        assert redirected.status_code == 307
        assert redirected.headers['location'] == 'https://beta.example.test/probe'


def test_backup_is_private_exclusive_and_does_not_create_missing_source(tmp_path):
    source = get_connection()
    destination = tmp_path / 'backup.sqlite3'
    backup_database(str(destination))
    assert destination.stat().st_mode & 0o777 == 0o600
    with sqlite3.connect(destination) as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    with pytest.raises(FileExistsError):
        backup_database(str(destination))
    missing = tmp_path / 'missing.db'
    with pytest.raises(sqlite3.OperationalError):
        backup_database(str(tmp_path / 'failed.sqlite3'), str(missing))
    assert not missing.exists()
    assert not (tmp_path / 'failed.sqlite3').exists()


@pytest.mark.asyncio
async def test_checkout_reserves_before_provider_await(payment_env, monkeypatch):
    owner, _ = _create_verified_user('concurrent-checkout@example.com')
    entered, release = asyncio.Event(), asyncio.Event()
    original_create = payment_env.payment_requests.create
    calls = []

    async def paused_create(payment_data):
        calls.append(payment_data.order_code)
        entered.set()
        await release.wait()
        return await original_create(payment_data)

    monkeypatch.setattr(payment_env.payment_requests, 'create', paused_create)
    task = asyncio.create_task(payments.create_plan_order(owner, 'pro', 'checkout-key-1'))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        other = await payments.create_plan_order(owner, 'pro', 'checkout-key-2')
        assert other['status'] == 'processing'
        assert len(calls) == 1
    finally:
        release.set()
    created = await task
    assert created['order_id'] == other['order_id']
    assert created['status'] == 'pending'
    assert get_connection().execute('SELECT COUNT(*) FROM payment_orders').fetchone()[0] == 1


@pytest.mark.asyncio
async def test_uncertain_checkout_keeps_reservation(payment_env, monkeypatch):
    owner, _ = _create_verified_user('uncertain-checkout@example.com')
    calls = []

    async def uncertain(payment_data):
        calls.append(payment_data.order_code)
        raise TimeoutError('private provider error')

    monkeypatch.setattr(payment_env.payment_requests, 'create', uncertain)
    with pytest.raises(HTTPException) as error:
        await payments.create_plan_order(owner, 'pro', 'uncertain-key-1')
    assert error.value.status_code == 502
    retry = await payments.create_plan_order(owner, 'pro', 'uncertain-key-2')
    assert retry['status'] == 'processing'
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_fast_signed_webhook_does_not_get_reverted_by_creation(payment_env, monkeypatch):
    import json
    from backend.tests.test_payos_payments import _make_signed_webhook_payload
    owner, _ = _create_verified_user('fast-webhook@example.com')
    original = payment_env.payment_requests.create

    async def pay_before_return(payment_data):
        response = await original(payment_data)
        payload = _make_signed_webhook_payload(payment_data.order_code, payment_data.amount, response.payment_link_id)
        assert (await payments.process_payos_webhook(json.dumps(payload).encode()))['status'] == 'processed'
        return response

    monkeypatch.setattr(payment_env.payment_requests, 'create', pay_before_return)
    order = await payments.create_plan_order(owner, 'pro', 'fast-webhook-key')
    assert order['status'] == 'paid' and order['fulfilled_at']
    assert get_connection().execute("SELECT COUNT(*) FROM credit_transactions WHERE idempotency_key LIKE 'payos:%'").fetchone()[0] == 1


@pytest.mark.asyncio
async def test_unexpected_private_error_is_redacted_and_not_cached(monkeypatch, caplog):
    from fastapi import FastAPI
    from backend.app.main import AuthenticationHeaders
    beta(monkeypatch)
    probe = FastAPI()
    probe.add_middleware(AuthenticationHeaders)
    @probe.get('/api/v1/failure')
    def fail():
        raise RuntimeError('private-provider-secret')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=probe), base_url='https://beta.example.test') as client:
        response = await client.get('/api/v1/failure')
    assert response.status_code == 500
    assert 'private-provider-secret' not in response.text
    assert 'private-provider-secret' not in caplog.text
    assert response.json()['request_id'] == response.headers['x-request-id']
    assert 'no-store' in response.headers['cache-control']
