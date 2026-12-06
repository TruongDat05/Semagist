"""Password-recovery feedback uses isolated SQLite and a captured mail transport."""
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import transactional_email
from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.main import app
from backend.app.routes import accounts


@pytest.fixture
def mailbox(monkeypatch):
    monkeypatch.setattr(get_settings(), 'auth_required', True)
    sent = []
    monkeypatch.setattr(transactional_email, 'deliver_email', lambda kind, email, **data: sent.append((kind, email, data)))
    return sent


def seed(*, verified=1, active=1, password=True):
    with transaction() as conn:
        conn.execute('INSERT INTO accounts(account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                     ('recovery-user', 'reader@example.org', accounts.password_hash('a secure research passphrase') if password else '',
                      'Reader', '', '', 'Retrieval', verified, time.time()))
        accounts.ensure_governance(conn, 'recovery-user', is_active=active)


def test_unknown_email_offers_registration_without_claiming_delivery(mailbox):
    with TestClient(app) as client:
        result = client.post('/api/v1/auth/forgot-password', json={'email': 'missing@example.org'})
    assert result.status_code == 404
    assert result.json()['detail']['code'] == 'account_not_found'
    assert 'create an account' in result.json()['detail']['message'].lower()
    assert mailbox == []
    assert not get_connection().execute('SELECT 1 FROM password_resets').fetchone()


def test_existing_account_reports_check_inbox_only_after_transport_accepts(mailbox, monkeypatch):
    seed()
    accepted = []
    def deliver(kind, email, **data):
        # The link must already have its hashed, usable capability in SQLite.
        row = get_connection().execute('SELECT token_hash FROM password_resets').fetchone()
        assert row and row['token_hash'] == accounts.digest(data['token'])
        accepted.append(True)
        mailbox.append((kind, email, data))
    monkeypatch.setattr(transactional_email, 'deliver_email', deliver)
    with TestClient(app) as client:
        result = client.post('/api/v1/auth/forgot-password', json={'email': 'reader@example.org'})
    assert result.status_code == 200
    assert accepted == [True]
    assert 'check your inbox' in result.json()['message'].lower()
    assert len(mailbox) == 1 and mailbox[0][:2] == ('password_reset', 'reader@example.org')
    assert 'token' not in result.json()


@pytest.mark.parametrize('verified,active,code', [
    (0, 1, 'verification_required'),
    (1, 0, 'account_suspended'),
])
def test_ineligible_existing_accounts_get_actionable_feedback_without_email(mailbox, verified, active, code):
    seed(verified=verified, active=active)
    with TestClient(app) as client:
        result = client.post('/api/v1/auth/forgot-password', json={'email': 'reader@example.org'})
    assert result.status_code == 403
    assert result.json()['detail']['code'] == code
    assert mailbox == []
    assert not get_connection().execute('SELECT 1 FROM password_resets').fetchone()


@pytest.mark.parametrize('failure', [HTTPException(503, 'private provider failure'), RuntimeError('private transport failure')])
def test_delivery_failure_reports_retry_and_revokes_only_failed_token(mailbox, monkeypatch, failure):
    seed()
    def fail(*args, **kwargs):
        raise failure
    monkeypatch.setattr(transactional_email, 'deliver_email', fail)
    with TestClient(app, raise_server_exceptions=False) as client:
        result = client.post('/api/v1/auth/forgot-password', json={'email': 'reader@example.org'})
    assert result.status_code == 503
    assert result.json()['detail']['code'] == 'reset_delivery_failed'
    assert 'private' not in result.text
    assert not get_connection().execute('SELECT 1 FROM password_resets').fetchone()


def test_unknown_lookup_keeps_per_email_rate_limit_and_retry_after(mailbox):
    with TestClient(app) as client:
        results = [client.post('/api/v1/auth/forgot-password', json={'email': 'missing@example.org'}) for _ in range(4)]
    assert [r.status_code for r in results] == [404, 404, 404, 429]
    assert int(results[-1].headers['Retry-After']) > 0
    assert mailbox == []


def test_failed_delivery_does_not_revoke_a_newer_concurrent_reset(mailbox, monkeypatch):
    seed()
    newer_hash = accounts.digest('newer concurrent reset capability')
    def fail_after_another_request(*args, **kwargs):
        with transaction() as conn:
            conn.execute('INSERT INTO password_resets(token_hash,account_id,expires_at) VALUES (?,?,?)',
                         (newer_hash, 'recovery-user', time.time() + accounts.RESET_SECONDS))
        raise HTTPException(503, 'Unavailable')
    monkeypatch.setattr(transactional_email, 'deliver_email', fail_after_another_request)
    with TestClient(app) as client:
        result = client.post('/api/v1/auth/forgot-password', json={'email': 'reader@example.org'})
    assert result.status_code == 503
    assert [row['token_hash'] for row in get_connection().execute('SELECT token_hash FROM password_resets')] == [newer_hash]
