"""Atomic reconciliation tests for uncertain credit holds and admin wallet inspection."""
import time

import pytest
from fastapi.testclient import TestClient

from backend.app import credits
from backend.app.core.credit_schema import migrate_credit_schema
from backend.app.core.db import get_connection, transaction
from backend.app.core.entitlement_schema import migrate_entitlements
from backend.app.main import app
from backend.app.routes import accounts
from backend.app.telemetry.usage import record_usage


def _seed_user(owner: str, email: str, *, role: str = 'user') -> str:
    with transaction() as conn:
        conn.execute(
            '''INSERT INTO accounts(account_id,email,password_hash,full_name,phone,
                                    personal_info,research_interests,verified,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)''',
            (owner, email, '', owner, '', '', 'ML', 1, time.time()),
        )
        accounts.ensure_governance(conn, owner, role=role)
        token = accounts.issue_session(conn, owner)
    return token


@pytest.fixture(autouse=True)
def credit_schemas():
    db = get_connection()
    migrate_credit_schema(db)
    migrate_entitlements(db)
    db.commit()


def test_reconcile_uncertain_preexisting_usage_once_and_replay_safe():
    user_token = _seed_user('user_1', 'user1@example.org', role='user')
    admin_token = _seed_user('admin_1', 'admin1@example.org', role='admin')
    credits.grant_credits('user_1', 5000, 'topup', 'seed-grant-1')

    hold = credits.reserve_hold('user_1', 'op-timeout', 'chat-model', 1000, 1000)
    credits.mark_dispatched(hold['hold_id'])
    record_usage(
        'user_1',
        'draft0',
        'default',
        'chat-model',
        0,
        0,
        status='timeout',
        error_type='TimeoutError',
        idempotency_key='funded:' + hold['hold_id'],
        billing_attempt_id=hold['hold_id'],
        settlement_uncertain=True,
    )

    payload = {
        'input_tokens': 1000,
        'output_tokens': 1000,
        'cached_tokens': 200,
        'reasoning_tokens': 100,
        'verified_zero_cost': False,
        'evidence_ref': 'provider-invoice-inv-2026-001',
        'reason': 'Confirmed token counts from provider request log after timeout.',
        'idempotency_key': 'reconcile-idem-001',
    }

    with TestClient(app) as client:
        # Ordinary user is forbidden.
        forbidden = client.post(
            f"/api/v1/admin/credits/holds/{hold['hold_id']}/reconcile",
            headers={'Authorization': f'Bearer {user_token}'},
            json=payload,
        )
        assert forbidden.status_code == 403

        res = client.post(
            f"/api/v1/admin/credits/holds/{hold['hold_id']}/reconcile",
            headers={'Authorization': f'Bearer {admin_token}'},
            json=payload,
        )
        assert res.status_code == 200
        body = res.json()
        assert body['status'] == 'settled'
        assert body['usage_status'] == 'reconciled'
        assert body['credits_debited'] > 0
        assert 'pricing_json' not in body

        # Exact replay with same idempotency_key returns identical result without double charge.
        replay = client.post(
            f"/api/v1/admin/credits/holds/{hold['hold_id']}/reconcile",
            headers={'Authorization': f'Bearer {admin_token}'},
            json=payload,
        )
        assert replay.status_code == 200
        assert replay.json() == body

        # Reusing key for different payload returns 409.
        conflict = client.post(
            f"/api/v1/admin/credits/holds/{hold['hold_id']}/reconcile",
            headers={'Authorization': f'Bearer {admin_token}'},
            json={**payload, 'output_tokens': 500},
        )
        assert conflict.status_code == 409

        # New key on already settled hold returns 409.
        already_settled = client.post(
            f"/api/v1/admin/credits/holds/{hold['hold_id']}/reconcile",
            headers={'Authorization': f'Bearer {admin_token}'},
            json={**payload, 'idempotency_key': 'reconcile-idem-002'},
        )
        assert already_settled.status_code == 409

        # Admin wallet inspection returns transactions, lots, and sanitized holds.
        ent = client.get(
            '/api/v1/admin/credits/users/user_1/entitlements',
            headers={'Authorization': f'Bearer {admin_token}'},
        )
        assert ent.status_code == 200
        ent_body = ent.json()
        assert len(ent_body['lots']) == 1
        assert len(ent_body['transactions']) >= 2
        assert ent_body['wallet']['held_credits'] == 0
        assert all('pricing_json' not in h for h in ent_body['holds'])

    db = get_connection()
    usage_rows = db.execute(
        'SELECT * FROM usage_ledger WHERE billing_attempt_id=?',
        (hold['hold_id'],),
    ).fetchall()
    assert len(usage_rows) == 1
    assert usage_rows[0]['input_tokens'] == 1000
    assert usage_rows[0]['output_tokens'] == 1000
    assert usage_rows[0]['cached_tokens'] == 200
    assert usage_rows[0]['reasoning_tokens'] == 100
    assert usage_rows[0]['status'] == 'reconciled'
    assert usage_rows[0]['error_type'] is None
    assert db.execute(
        "SELECT COUNT(*) FROM credit_transactions WHERE hold_id=? AND kind='debit'",
        (hold['hold_id'],),
    ).fetchone()[0] == 1
    assert db.execute(
        "SELECT COUNT(*) FROM admin_audit_logs WHERE action='reconcile_credit_hold' AND target_id=?",
        (hold['hold_id'],),
    ).fetchone()[0] == 1


def test_zero_cost_reconciliation_requires_explicit_verification_and_creates_usage_if_missing():
    admin_token = _seed_user('admin_2', 'admin2@example.org', role='admin')
    _seed_user('user_2', 'user2@example.org', role='user')
    credits.grant_credits('user_2', 1000, 'topup', 'seed-grant-2')

    hold = credits.reserve_hold('user_2', 'op-crash', 'chat-model', 500, 500)
    credits.mark_dispatched(hold['hold_id'])
    assert credits.reconcile_holds(older_than_seconds=0) == {'released': 0, 'uncertain': 1}

    with TestClient(app) as client:
        denied = client.post(
            f"/api/v1/admin/credits/holds/{hold['hold_id']}/reconcile",
            headers={'Authorization': f'Bearer {admin_token}'},
            json={
                'input_tokens': 0,
                'output_tokens': 0,
                'verified_zero_cost': False,
                'evidence_ref': 'provider-req-000',
                'reason': 'Checking whether request reached upstream.',
                'idempotency_key': 'zero-unverified-1',
            },
        )
        assert denied.status_code == 422
        assert credits.wallet_summary('user_2')['held_credits'] > 0

        released = client.post(
            f"/api/v1/admin/credits/holds/{hold['hold_id']}/reconcile",
            headers={'Authorization': f'Bearer {admin_token}'},
            json={
                'input_tokens': 0,
                'output_tokens': 0,
                'verified_zero_cost': True,
                'evidence_ref': 'provider-absent-log-404',
                'reason': 'Verified upstream received zero tokens and billed $0.',
                'idempotency_key': 'zero-verified-1',
            },
        )
        assert released.status_code == 200
        data = released.json()
        assert data['status'] == 'settled'
        assert data['usage_status'] == 'reconciled_zero_cost'
        assert data['credits_debited'] == 0
        assert data['actual_cost_usd'] == 0.0
        assert credits.wallet_summary('user_2')['held_credits'] == 0
        assert credits.wallet_summary('user_2')['available_credits'] == 1000

    usage_rows = get_connection().execute(
        'SELECT * FROM usage_ledger WHERE billing_attempt_id=?',
        (hold['hold_id'],),
    ).fetchall()
    assert len(usage_rows) == 1
    assert usage_rows[0]['status'] == 'reconciled_zero_cost'


def test_grant_rejects_simultaneous_days_and_expires_at():
    admin_token = _seed_user('admin_3', 'admin3@example.org', role='admin')
    _seed_user('user_3', 'user3@example.org', role='user')
    with TestClient(app) as client:
        res = client.post(
            '/api/v1/admin/credits/users/user_3/grant',
            headers={'Authorization': f'Bearer {admin_token}'},
            json={
                'source_type': 'pro',
                'days': 30,
                'expires_at': time.time() + 86400,
                'revenue_vnd': 50000,
                'idempotency_key': 'grant-both-fields-1',
            },
        )
        assert res.status_code == 422
