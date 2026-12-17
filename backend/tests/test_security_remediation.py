"""Security regressions against pytest's disposable database, never production."""
import time

import pytest
from fastapi import HTTPException

from backend.app import credits
from backend.app.core.admin_bootstrap import bootstrap_super_admin
from backend.tests.conftest import TEST_ADMIN_EMAIL
from backend.app.core.db import get_connection, transaction
from backend.app.core.limits import check_budget_or_raise
from backend.app.routes.accounts import ensure_governance
from backend.tests.test_payos_payments import payment_env, _create_verified_user


def seed_account(owner='security-admin', role='super_admin', verified=1, active=1):
    with transaction() as db:
        db.execute("INSERT INTO accounts(account_id,email,password_hash,verified,created_at,full_name,phone,personal_info,research_interests) VALUES(?,?,?,?,?,'Security test','','','Research')",
                   (owner, TEST_ADMIN_EMAIL if owner == 'security-admin' else owner+'@example.test', 'existing-hash', verified, time.time()))
        ensure_governance(db, owner, role=role, is_active=active)
    return owner


@pytest.mark.parametrize('role,verified,active', [('user', 0, 1), ('user', 1, 1), ('admin', 1, 1), ('super_admin', 1, 0)])
def test_bootstrap_never_upgrades_or_reactivates_existing_accounts(monkeypatch, role, verified, active):
    seed_account(role=role, verified=verified, active=active)
    monkeypatch.setenv('ADMIN_INITIAL_PASSWORD', 'Bootstrap-test-password')
    before = dict(get_connection().execute('SELECT * FROM accounts').fetchone())
    bootstrap_super_admin()
    after = dict(get_connection().execute('SELECT * FROM accounts').fetchone())
    governance = get_connection().execute('SELECT * FROM account_governance').fetchone()
    assert before == after
    assert (governance['role'], governance['is_active']) == (role, active)


def test_bootstrap_preserves_valid_admin_and_does_not_reset_other_roles(monkeypatch):
    seed_account()
    monkeypatch.setenv('ADMIN_INITIAL_PASSWORD', 'Bootstrap-test-password')
    assert bootstrap_super_admin()['role'] == 'super_admin'
    with transaction() as db:
        db.execute("UPDATE account_governance SET role='user'")
    with pytest.raises(ValueError):
        bootstrap_super_admin(reset_password=True)
    assert get_connection().execute('SELECT password_hash FROM accounts').fetchone()[0] == 'existing-hash'


def set_budget(daily=None, monthly=None):
    with transaction() as db:
        db.execute('UPDATE billing_settings SET daily_budget_usd=?,monthly_budget_usd=?,enforce_hard_cap=1 WHERE id=1', (daily, monthly))


@pytest.mark.parametrize('window', ['daily', 'monthly'])
def test_admin_global_budget_is_atomic_and_personal_credits_stay_free(window):
    owner = seed_account()
    set_budget(**{window: .005})
    first = credits.reserve_hold(owner, 'admin-first', 'chat-model', 1000, 1000)
    assert first['reserved_microrc'] == 0
    with pytest.raises(HTTPException) as denied:
        credits.reserve_hold(owner, 'admin-second', 'chat-model', 1000, 1000)
    assert denied.value.detail['code'] == 'SERVICE_BUDGET_REACHED'
    settled = credits.settle_hold(first['hold_id'], 1000, 1000)
    assert settled['charged_microrc'] == settled['uncollected_microrc'] == 0
    assert settled['actual_cost_usd'] > 0


def test_admin_preflight_obeys_global_budget_and_unset_budgets_stay_unset():
    owner = seed_account()
    set_budget(daily=0)
    with pytest.raises(HTTPException):
        check_budget_or_raise(owner)
    set_budget()
    check_budget_or_raise(owner)
    credits.reserve_hold(owner, 'no-budget-configured', 'chat-model', 1000, 1000)
    row = get_connection().execute('SELECT daily_budget_usd,monthly_budget_usd FROM billing_settings').fetchone()
    assert tuple(row) == (None, None)


def test_concurrent_admin_reservations_cannot_exceed_global_budget():
    from concurrent.futures import ThreadPoolExecutor
    owner = seed_account()
    set_budget(daily=.005)
    def reserve(index):
        try:
            return credits.reserve_hold(owner, f'parallel-{index}', 'chat-model', 1000, 1000)['hold_id']
        except HTTPException as error:
            assert error.detail['code'] == 'SERVICE_BUDGET_REACHED'
            return None
    with ThreadPoolExecutor(max_workers=4) as workers:
        assert sum(value is not None for value in workers.map(reserve, range(4))) == 1


def test_unpriced_admin_request_cannot_bypass_a_configured_global_budget():
    owner = seed_account()
    set_budget(monthly=1)
    with pytest.raises(HTTPException) as denied:
        credits.reserve_hold(owner, 'unpriced', 'model-without-pricing', 1000, 1000)
    assert denied.value.detail['code'] == 'PRICING_UNAVAILABLE'


@pytest.mark.asyncio
async def test_unsigned_webhooks_never_persist_attacker_payloads(payment_env):
    from backend.app import payments
    for body in [b'not-json', b'{"data":{"orderCode":123,"description":"attacker-data"},"signature":"invalid"}'] * 3:
        with pytest.raises(HTTPException) as denied:
            await payments.process_payos_webhook(body)
        assert denied.value.status_code == 400
    assert get_connection().execute('SELECT COUNT(*) FROM payment_webhook_logs').fetchone()[0] == 0


@pytest.mark.asyncio
async def test_payos_polling_shares_calls_and_returns_fresh_database_state(payment_env, monkeypatch):
    import asyncio
    from backend.app import payments
    owner, _ = _create_verified_user('polling@example.test')
    order = await payments.create_plan_order(owner, 'pro', 'poll-security-test')
    original = payment_env.payment_requests.get
    calls = []
    async def slow_get(code):
        calls.append(code)
        await asyncio.sleep(.01)
        return await original(code)
    monkeypatch.setattr(payment_env.payment_requests, 'get', slow_get)
    await asyncio.gather(*(payments.sync_order_with_payos(order) for _ in range(12)))
    await payments.sync_order_with_payos(order)
    assert len(calls) == 1
    with transaction() as db:
        db.execute("UPDATE payment_orders SET status='paid',fulfilled_at=? WHERE order_id=?", (time.time(), order['order_id']))
    assert (await payments.sync_order_with_payos(order))['status'] == 'paid'


def test_notebook_metadata_is_owner_scoped():
    from backend.app.routes.notebooks import _lookup_paper_metadata
    from backend.app.ingest import _ingest_paper, compute_content_hash
    from backend.app.core.schemas import PaperIngestRequest, SectionInput, ParagraphInput
    req = PaperIngestRequest(title='Private custom title', arxiv_id='1706.03762', version='v7',
        canonical_url='https://arxiv.org/html/1706.03762v7',
        sections=[SectionInput(id='s', heading='Test', path='Test', order=0)],
        paragraphs=[ParagraphInput(id='p', section_id='s', section_path='Test', text='Research context for this paper.')])
    _ingest_paper(req, 'alice', compute_content_hash(req), None)
    assert _lookup_paper_metadata(get_connection(), '1706.03762v7', 'bob')[0] == ''
    assert _lookup_paper_metadata(get_connection(), '1706.03762v7', 'alice')[0] == 'Private custom title'


@pytest.mark.asyncio
@pytest.mark.parametrize('plan,limit', [('free', 5), ('pro', 10), ('max', 20), ('expired-pro', 5), ('ultimate', 20)])
async def test_notebook_plan_limits_preserve_existing_data(plan, limit):
    import httpx
    from backend.app.main import app
    owner = seed_account(owner='notebook-quota', role='admin' if plan == 'ultimate' else 'user')
    if plan in ('pro', 'max', 'expired-pro'):
        with transaction() as db:
            db.execute('INSERT INTO account_plans VALUES(?,?,?,?)',
                       (owner, 'pro' if plan == 'expired-pro' else plan, time.time() + (-1 if plan == 'expired-pro' else 3600), time.time()))
    headers = {'Authorization': 'Bearer ' + owner}
    payload = {'blocks': [{'id': 'note', 'text': 'Keep this research note'}]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test', headers=headers) as client:
        for i in range(limit):
            saved = await client.put(f'/api/v1/notebooks/2601.{i:05d}', json=payload)
            assert saved.status_code == 200, saved.text
        blocked = await client.put('/api/v1/notebooks/2602.99999', json=payload)
        assert blocked.status_code == 409
        assert blocked.json()['detail']['code'] == 'NOTEBOOK_COUNT_LIMIT'
        assert (await client.put('/api/v1/notebooks/2601.00000', json=payload)).status_code == 200
        assert len((await client.get('/api/v1/notebooks')).json()) == limit


@pytest.mark.asyncio
async def test_concurrent_notebook_creates_do_not_bypass_free_limit():
    import asyncio
    import httpx
    from backend.app.main import app
    payload = {'blocks': [{'id': 'note', 'text': 'Research note'}]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test', headers={'Authorization': 'Bearer nb-parallel'}) as client:
        results = await asyncio.gather(*(client.put(f'/api/v1/notebooks/2601.{i:05d}', json=payload) for i in range(12)))
        assert sum(result.status_code == 200 for result in results) == 5
        assert sum(result.status_code == 409 for result in results) == 7


@pytest.mark.asyncio
async def test_plan_downgrade_keeps_existing_notebooks_editable():
    import httpx
    from backend.app.main import app
    owner = 'nb-downgrade'
    with transaction() as db:
        db.execute('INSERT INTO account_plans VALUES(?,?,?,?)', (owner, 'pro', time.time()+3600, time.time()))
    payload = {'blocks': [{'id': 'note', 'text': 'Preserved research'}]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test', headers={'Authorization': 'Bearer '+owner}) as client:
        for i in range(6):
            assert (await client.put(f'/api/v1/notebooks/2601.{i:05d}', json=payload)).status_code == 200
        with transaction() as db:
            db.execute('UPDATE account_plans SET expires_at=? WHERE owner_id=?', (time.time()-1, owner))
        assert len((await client.get('/api/v1/notebooks')).json()) == 6
        assert (await client.put('/api/v1/notebooks/2601.00000', json=payload)).status_code == 200
        assert (await client.put('/api/v1/notebooks/2602.00000', json=payload)).status_code == 409


@pytest.mark.asyncio
async def test_notebook_write_rate_and_disk_guard_leave_reads_and_deletes_usable(monkeypatch):
    import httpx
    from backend.app.main import app
    from backend.app.routes import notebooks
    from backend.app.core import capacity
    monkeypatch.setattr(notebooks, 'NOTEBOOK_WRITES_PER_MINUTE', 2)
    payload = {'blocks': [{'id': 'note', 'text': 'Research note'}]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test', headers={'Authorization': 'Bearer nb-write'}) as client:
        for _ in range(2):
            assert (await client.put('/api/v1/notebooks/2601.00000', json=payload)).status_code == 200
        blocked = await client.put('/api/v1/notebooks/2601.00000', json=payload)
        assert blocked.status_code == 429 and 'retry-after' in blocked.headers
        assert (await client.get('/api/v1/notebooks/2601.00000')).status_code == 200
        assert (await client.delete('/api/v1/notebooks/2601.00000')).status_code == 200
    monkeypatch.setattr(notebooks, 'NOTEBOOK_WRITES_PER_MINUTE', 120)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test', headers={'Authorization': 'Bearer nb-disk'}) as client:
        assert (await client.put('/api/v1/notebooks/2601.00000', json=payload)).status_code == 200
        def full_disk():
            raise HTTPException(503, 'Disk capacity unavailable', headers={'Retry-After': '5'})
        monkeypatch.setattr(capacity, 'ensure_work_capacity', full_disk)
        bigger = {'blocks': [{'id': 'note', 'text': 'Research note with more content'}]}
        assert (await client.put('/api/v1/notebooks/2601.00000', json=bigger)).status_code == 503
        smaller = {'blocks': [{'id': 'note', 'text': 'Keep'}]}
        assert (await client.put('/api/v1/notebooks/2601.00000', json=smaller)).status_code == 200
        assert (await client.get('/api/v1/notebooks/2601.00000')).json()['blocks'][0]['text'] == 'Keep'


@pytest.mark.asyncio
async def test_security_headers_are_observation_only_and_preserve_clipboard():
    import httpx
    from backend.app.main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        for path in ['/api/v1/health', '/api/v1/unknown-route']:
            response = await client.get(path)
            assert "script-src 'self'" in response.headers['content-security-policy-report-only']
            assert 'https://static.cloudflareinsights.com' in response.headers['content-security-policy-report-only']
            assert 'content-security-policy' not in response.headers
            assert 'report-uri' not in response.headers['content-security-policy-report-only']
            assert 'camera=()' in response.headers['permissions-policy']
            assert 'clipboard-write=(self)' in response.headers['permissions-policy']
            assert 'bluetooth=' not in response.headers['permissions-policy']
            assert 'cross-origin-opener-policy' not in response.headers
            assert 'cross-origin-resource-policy' not in response.headers


@pytest.mark.asyncio
async def test_sensitive_admin_mutations_require_recent_auth_and_password_refresh(monkeypatch):
    import httpx
    from backend.app.main import app
    from backend.app.routes import accounts
    from backend.app.core.config import get_settings
    owner = seed_account()
    target = seed_account('security-target', role='user')
    with transaction() as db:
        db.execute('UPDATE accounts SET password_hash=? WHERE account_id=?', (accounts.password_hash('Admin-current-password'), owner))
        token = accounts.issue_session(db, owner)
        db.execute('UPDATE account_sessions SET authenticated_at=0 WHERE account_id=?', (owner,))
    monkeypatch.setenv('AUTH_REQUIRED', 'true')
    get_settings.cache_clear()
    headers = {'Authorization': 'Bearer ' + token}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test', headers=headers) as client:
        assert (await client.get('/api/v1/admin/credits/settings')).status_code == 200
        actions = [
            ('PATCH', f'/api/v1/admin/users/{target}/role', {'role': 'admin'}),
            ('PUT', '/api/v1/admin/credits/settings', {}),
            ('POST', '/api/v1/admin/payments/confirm-webhook', {}),
            ('POST', '/api/v1/admin/payments/orders/missing/reconcile', {'action': 'fulfill'}),
            ('PUT', '/api/v1/admin/operations', {}),
        ]
        for method, path, body in actions:
            response = await client.request(method, path, json=body)
            assert response.status_code == 403, response.text
            assert response.json()['detail']['code'] == 'ADMIN_REAUTH_REQUIRED'
        assert get_connection().execute('SELECT role FROM account_governance WHERE account_id=?', (target,)).fetchone()[0] == 'user'
        assert (await client.post('/api/v1/auth/reauthenticate', json={'password': 'wrong'})).status_code == 401
        assert (await client.post('/api/v1/auth/reauthenticate', json={'password': 'Admin-current-password'})).status_code == 200
        assert (await client.patch(f'/api/v1/admin/users/{target}/role', json={'role': 'admin'})).status_code == 200
