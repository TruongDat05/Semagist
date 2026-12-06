"""Real auth-boundary regressions; all mail and storage are isolated fixtures."""
import time

import pytest
from fastapi.testclient import TestClient
from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.main import app
from backend.app.routes import accounts
from backend.app import transactional_email

PASSWORD = 'a secure research passphrase'
EMAIL = 'pending@example.org'

@pytest.fixture
def mailbox(monkeypatch):
    monkeypatch.setattr(get_settings(), 'auth_required', True)
    sent = []
    monkeypatch.setattr(accounts, 'deliver_code', lambda address, code: sent.append((address, code)))
    monkeypatch.setattr(transactional_email, 'deliver_email', lambda *args, **kwargs: None)
    return sent


def seed_pending():
    with transaction() as conn:
        conn.execute('INSERT INTO accounts(account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                     ('legacy_pending', EMAIL, accounts.password_hash(PASSWORD), 'Researcher', '', 'Preserve me', 'RAG', 0, time.time()))


def test_legacy_pending_login_routes_to_otp_without_issuing_session(mailbox):
    seed_pending()
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/login', json={'email': EMAIL, 'password': PASSWORD})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload['verification_required'] is True and 'token' not in payload
        assert payload['email'] == EMAIL and len(payload['registration_id']) >= 40
        assert mailbox[-1][0] == EMAIL
        assert not get_connection().execute('SELECT 1 FROM account_sessions').fetchone()
        result = client.post('/api/v1/auth/verify', json={'registration_id': payload['registration_id'], 'code': mailbox[-1][1]})
        assert result.status_code == 200
        assert client.post('/api/v1/auth/login', json={'email': EMAIL, 'password': PASSWORD}).json()['user']['id'] == 'legacy_pending'
        assert client.post('/api/v1/auth/verify', json={'registration_id': payload['registration_id'], 'code': mailbox[-1][1]}).status_code == 400
    assert get_connection().execute('SELECT personal_info FROM accounts').fetchone()[0] == 'Preserve me'


def test_pending_login_respects_existing_otp_cooldown(mailbox):
    seed_pending()
    with TestClient(app) as client:
        first = client.post('/api/v1/auth/login', json={'email': EMAIL, 'password': PASSWORD}).json()
        second = client.post('/api/v1/auth/login', json={'email': EMAIL, 'password': PASSWORD})
        assert second.status_code == 200
        assert second.json()['verification_required'] is True
        assert second.json()['resend_after'] > 0
        assert len(mailbox) == 1
        assert client.post('/api/v1/auth/verify', json={'registration_id': first['registration_id'], 'code': mailbox[0][1]}).status_code == 200


def test_resend_by_email_reports_real_cooldown_instead_of_fake_challenge(mailbox):
    seed_pending()
    with TestClient(app) as client:
        with transaction() as conn:
            _, code = accounts.create_challenge(conn, 'legacy_pending', EMAIL)
        accounts.deliver_code(EMAIL, code)
        second = client.post('/api/v1/auth/resend-by-email', json={'email': EMAIL})
        assert second.status_code == 429, second.text
        assert int(second.headers['Retry-After']) > 0
        assert 'registration_id' not in second.json()
        assert len(mailbox) == 1


def test_unknown_account_and_wrong_password_share_actionable_response(mailbox):
    seed_pending()
    with TestClient(app) as client:
        responses = [client.post('/api/v1/auth/login', json={'email': email, 'password': 'wrong password'}) for email in [EMAIL, 'unknown@example.org']]
        assert [r.status_code for r in responses] == [401, 401]
        assert responses[0].json() == responses[1].json()
        assert 'create an account' in responses[0].json()['detail'].lower()
        assert mailbox == []


def test_pending_login_mail_failure_is_retryable_without_session(mailbox, monkeypatch):
    from fastapi import HTTPException
    seed_pending()
    def unavailable(*args):
        raise HTTPException(503, 'Verification email unavailable. Please try again.')
    monkeypatch.setattr(accounts, 'deliver_code', unavailable)
    with TestClient(app) as client:
        result = client.post('/api/v1/auth/login', json={'email': EMAIL, 'password': PASSWORD})
        assert result.status_code == 503
        assert 'token' not in result.json()
        assert not get_connection().execute('SELECT 1 FROM email_verifications').fetchone()
        assert not get_connection().execute('SELECT 1 FROM account_sessions').fetchone()


def test_configured_eight_digit_code_is_issued_and_verified(mailbox, monkeypatch):
    monkeypatch.setattr(get_settings(), 'otp_length', 8)
    seed_pending()
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/login', json={'email': EMAIL, 'password': PASSWORD}).json()
        assert response['otp_length'] == 8 and len(mailbox[-1][1]) == 8
        assert client.post('/api/v1/auth/verify', json={'registration_id': response['registration_id'], 'code': mailbox[-1][1]}).status_code == 200


def test_registration_and_recovery_cooldown_do_not_distinguish_existing_verified_email(mailbox):
    seed_pending()
    with transaction() as conn:
        conn.execute('UPDATE accounts SET verified=1')
    with TestClient(app) as client:
        for address in [EMAIL, 'brand-new@example.org']:
            registered = client.post('/api/v1/auth/register', json={'email': address, 'full_name': 'Researcher', 'password': PASSWORD})
            assert registered.status_code == 200
            recovered = client.post('/api/v1/auth/resend-by-email', json={'email': address})
            assert recovered.status_code == 429
            assert int(recovered.headers['Retry-After']) > 0
