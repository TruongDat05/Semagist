"""Verified account boundary, real mail adapter errors and isolated sessions."""
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.core.config import get_settings
from backend.app.core.db import get_connection
from backend.app.main import app
from backend.app.routes import accounts


@pytest.fixture
def mail(monkeypatch):
    monkeypatch.setenv('AUTH_REQUIRED', 'true')
    get_settings.cache_clear()
    sent = []
    monkeypatch.setattr(accounts, 'deliver_code', lambda email, code: sent.append((email, code)))
    return sent


def registration(email='researcher@gmail.com'):
    return dict(email=email, full_name='Test Researcher', phone='+84987654321',
                personal_info='Graduate student', research_interests='Information retrieval', password='a long research passphrase')


def register(client, mail, email='researcher@gmail.com'):
    response = client.post('/api/v1/auth/register', json=registration(email))
    assert response.status_code == 200, response.text
    challenge = response.json()['registration_id']
    assert mail[-1][0] == email
    assert 'code' not in response.json()
    return challenge, mail[-1][1]


def account(client, mail, email='researcher@gmail.com'):
    challenge, code = register(client, mail, email)
    assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=code)).status_code == 200
    response = client.post('/api/v1/auth/login', json={key: registration(email)[key] for key in ('email', 'password')})
    assert response.status_code == 200, response.text
    return response.json()


def test_registration_verification_login_session_and_logout(mail):
    with TestClient(app) as client:
        assert client.get('/api/v1/catalog/papers').status_code == 401
        assert client.post('/api/v1/session').status_code == 401
        assert client.get('/api/v1/session', headers={'Authorization': 'Bearer dev-default-user'}).status_code == 401
        challenge, code = register(client, mail)
        credentials = {key: registration()[key] for key in ('email', 'password')}
        pending = client.post('/api/v1/auth/login', json=credentials)
        assert pending.status_code == 200
        assert pending.json()['verification_required'] and 'token' not in pending.json()
        assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=code)).status_code == 200
        assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=code)).status_code == 400
        session = client.post('/api/v1/auth/login', json=credentials).json()
        headers = {'Authorization': 'Bearer ' + session['token']}
        assert client.get('/api/v1/auth/me', headers=headers).json()['email'] == credentials['email']
        assert client.get('/api/v1/catalog/fields', headers=headers).status_code == 200
        assert client.get('/api/v1/catalog/fields').status_code == 401
        assert client.post('/api/v1/auth/signout', headers=headers).status_code == 200
        assert client.get('/api/v1/auth/me', headers=headers).status_code == 401
        assert client.get('/api/v1/catalog/fields', headers=headers).status_code == 401
    row = get_connection().execute('SELECT password_hash FROM accounts').fetchone()
    assert credentials['password'] not in row['password_hash']
    assert row['password_hash'].startswith('pbkdf2_sha256$600000$')


def test_otp_attempt_limit_expiry_and_resend(mail):
    with TestClient(app) as client:
        challenge, code = register(client, mail)
        for _ in range(5):
            assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code='999999' if code != '999999' else '000000')).status_code == 400
        assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=code)).status_code == 400
        assert client.post('/api/v1/auth/resend', json=dict(registration_id=challenge)).status_code == 429
        conn = get_connection()
        conn.execute('UPDATE email_verifications SET sent_at=?', (time.time() - 61,))
        conn.commit()
        assert client.post('/api/v1/auth/resend', json=dict(registration_id=challenge)).status_code == 200
        replacement = mail[-1][1]
        assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=code)).status_code == 400
        conn.execute('UPDATE email_verifications SET expires_at=?', (time.time() - 1,)); conn.commit()
        assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=replacement)).status_code == 400


def test_mail_failure_is_not_success_and_no_code_is_exposed(mail, monkeypatch):
    def failed(*args): raise HTTPException(503, 'Email unavailable')
    monkeypatch.setattr(accounts, 'deliver_code', failed)
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/register', json=registration())
        assert response.status_code == 503
        assert 'registration_id' not in response.json()
    assert not get_connection().execute('SELECT * FROM email_verifications').fetchall()


def test_missing_smtp_configuration_fails_closed(monkeypatch):
    monkeypatch.setenv('SMTP_HOST', '')
    monkeypatch.setenv('SMTP_FROM', '')
    get_settings.cache_clear()
    with pytest.raises(HTTPException) as error:
        accounts.deliver_code('test@gmail.com', '123456')
    assert error.value.status_code == 503


def test_profile_and_expired_session(mail):
    with TestClient(app) as client:
        result = account(client, mail)
        headers = {'Authorization': 'Bearer ' + result['token']}
        profile = {key: registration()[key] for key in ('full_name', 'phone', 'personal_info', 'research_interests')}
        profile['full_name'] = 'Updated Name'
        assert client.put('/api/v1/auth/me', json=profile, headers=headers).json()['full_name'] == 'Updated Name'
        conn = get_connection(); conn.execute('UPDATE account_sessions SET expires_at=?', (time.time() - 1,)); conn.commit()
        assert client.get('/api/v1/auth/me', headers=headers).status_code == 401


def test_validation_and_login_rate_limit(mail):
    with TestClient(app) as client:
        for update in [dict(email='bad'), dict(password='short'), dict(phone='abc'), dict(research_interests='')]:
            assert client.post('/api/v1/auth/register', json=registration() | update).status_code == 422
        for _ in range(10):
            assert client.post('/api/v1/auth/login', json=dict(email='missing@gmail.com', password='bad password')).status_code == 401
        assert client.post('/api/v1/auth/login', json=dict(email='missing@gmail.com', password='bad password')).status_code == 429


def test_verified_account_needs_no_second_legacy_onboarding_and_revokes_legacy_logout(mail):
    with TestClient(app) as client:
        result = account(client, mail)
        headers = {'Authorization': 'bearer ' + result['token']}
        profile = client.get('/api/v1/account', headers=headers).json()
        assert profile['onboarded'] and profile['verified_email'] == registration()['email']
        assert client.post('/api/v1/auth/logout', headers=headers).status_code == 200
        assert client.get('/api/v1/auth/me', headers=headers).status_code == 401


def test_otp_configuration_respects_env_values(monkeypatch):
    from backend.app import transactional_email as email_mod
    monkeypatch.setenv('AUTH_REQUIRED', 'true')
    monkeypatch.setenv('SMTP_FROM', 'Semagist <noreply@semagist.example>')
    monkeypatch.setenv('OTP_EXPIRATION_MINUTES', '5')
    monkeypatch.setenv('OTP_MAX_ATTEMPTS', '3')
    monkeypatch.setenv('OTP_RESEND_COOLDOWN_SECONDS', '45')
    get_settings.cache_clear()
    sent = []
    monkeypatch.setattr(accounts, 'deliver_code', lambda addr, code: sent.append((addr, code)))
    msg = email_mod.render_email('verification', 'researcher@gmail.com', code='123456')
    assert '5 minutes' in msg.get_body(('plain',)).get_content()
    with TestClient(app) as client:
        res = client.post('/api/v1/auth/register', json=registration())
        assert res.status_code == 200
        assert res.json()['resend_after'] == 45
        challenge, code = res.json()['registration_id'], sent[-1][1]
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(3):
            assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=wrong)).status_code == 400
        assert client.post('/api/v1/auth/verify', json=dict(registration_id=challenge, code=code)).status_code == 400


def test_monthly_rename_limit_enforced_and_unlocked_after_30_days(mail):
    with TestClient(app) as client:
        result = account(client, mail)
        headers = {'Authorization': 'Bearer ' + result['token']}
        first = client.post('/api/v1/auth/rename', json={'full_name': 'Dr. Ada Lovelace'}, headers=headers)
        assert first.status_code == 200
        data = first.json()
        assert data['full_name'] == 'Dr. Ada Lovelace'
        assert data['next_name_change_at'] is not None

        # Updating research interests without changing name remains allowed anytime.
        keep_name = {
            'full_name': 'Dr. Ada Lovelace',
            'phone': '',
            'personal_info': 'Cambridge',
            'research_interests': 'Compilers and formal verification',
        }
        assert client.put('/api/v1/auth/me', json=keep_name, headers=headers).status_code == 200

        # Second rename within 30 days is rejected on both /auth/rename and /auth/me.
        assert client.post('/api/v1/auth/rename', json={'full_name': 'Another Name'}, headers=headers).status_code == 429
        assert client.put('/api/v1/auth/me', json=keep_name | {'full_name': 'Another Name'}, headers=headers).status_code == 429

        # Simulate 31 days passing; renaming succeeds again.
        with get_connection() as conn:
            conn.execute('UPDATE accounts SET name_changed_at=? WHERE account_id=?', (time.time() - 31 * 86400, result['user']['id']))
            conn.commit()
        unlocked = client.post('/api/v1/auth/rename', json={'full_name': 'Ada King'}, headers=headers)
        assert unlocked.status_code == 200 and unlocked.json()['full_name'] == 'Ada King'
