"""Security regressions for revocation, recovery, account mutation and OIDC trust."""
import base64
import hashlib
import json
import secrets
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.core.config import AppConfig, Settings, get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.main import app
from backend.app.routes import accounts, auth
from backend.app import transactional_email

PASSWORD = 'initial research passphrase'
NEW_PASSWORD = 'a new secure research passphrase'


@pytest.fixture
def secure_auth(monkeypatch):
    monkeypatch.setattr(get_settings(), 'auth_required', True)
    sent = []
    monkeypatch.setattr(transactional_email, 'deliver_email', lambda kind, email, **kwargs: sent.append((kind, email, kwargs)))
    return sent


def seed_account(email='researcher@example.org', *, password=PASSWORD):
    account_id = 'acct_' + email.split('@')[0]
    with transaction() as conn:
        conn.execute('INSERT INTO accounts(account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                     (account_id, email, accounts.password_hash(password) if password else '',
                      'Researcher', '', '', 'Information retrieval', 1, time.time()))
        token = accounts.issue_session(conn, account_id)
    return account_id, token


def headers(token):
    return {'Authorization': 'Bearer ' + token}


def test_password_reset_is_hashed_single_use_and_revokes_all_sessions(secure_auth):
    account_id, token = seed_account()
    with transaction() as conn:
        second = accounts.issue_session(conn, account_id)
        conn.execute('INSERT INTO oauth_states(state_hash,owner_id,session_hash,provider,redirect_uri,verifier,expires_at) VALUES (?,?,?,?,?,?,?)',
                     ('pending', account_id, accounts.digest(token), 'github', 'http://localhost:5173/', 'secret', time.time() + 600))
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/forgot-password', json={'email': 'researcher@example.org'})
        assert response.status_code == 200
        reset = next(row for row in secure_auth if row[0] == 'password_reset')[2]['token']
        row = get_connection().execute('SELECT * FROM password_resets').fetchone()
        assert row['token_hash'] == accounts.digest(reset) and row['token_hash'] != reset
        response = client.post('/api/v1/auth/reset-password', json={'token': reset, 'password': NEW_PASSWORD})
        assert response.status_code == 200
        for previous in (token, second):
            assert client.get('/api/v1/auth/me', headers=headers(previous)).status_code == 401
        assert not get_connection().execute('SELECT 1 FROM oauth_states').fetchone()
        assert not get_connection().execute('SELECT 1 FROM password_resets').fetchone()
        assert client.post('/api/v1/auth/reset-password', json={'token': reset, 'password': 'another secure passphrase'}).status_code == 400
        assert client.post('/api/v1/auth/login', json={'email': 'researcher@example.org', 'password': PASSWORD}).status_code == 401
        assert client.post('/api/v1/auth/login', json={'email': 'researcher@example.org', 'password': NEW_PASSWORD}).status_code == 200
    assert [row[0] for row in secure_auth].count('password_changed') == 1


def test_reset_expiration_and_failed_smtp_do_not_leave_usable_tokens(secure_auth, monkeypatch):
    seed_account()
    with TestClient(app) as client:
        client.post('/api/v1/auth/forgot-password', json={'email': 'researcher@example.org'})
        reset = secure_auth[-1][2]['token']
        with transaction() as conn:
            conn.execute('UPDATE password_resets SET expires_at=?', (time.time() - 1,))
        assert client.post('/api/v1/auth/reset-password', json={'token': reset, 'password': NEW_PASSWORD}).status_code == 400
        def failure(*args, **kwargs):
            raise HTTPException(503, 'Unavailable')
        monkeypatch.setattr(transactional_email, 'deliver_email', failure)
        known = client.post('/api/v1/auth/forgot-password', json={'email': 'researcher@example.org'})
        unknown = client.post('/api/v1/auth/forgot-password', json={'email': 'unknown@example.org'})
        assert known.status_code == 503 and known.json()['detail']['code'] == 'reset_delivery_failed'
        assert unknown.status_code == 404 and unknown.json()['detail']['code'] == 'account_not_found'
    assert not get_connection().execute('SELECT 1 FROM password_resets').fetchone()


def test_change_password_requires_current_password_and_rotates_every_session(secure_auth):
    account_id, token = seed_account()
    with transaction() as conn:
        second = accounts.issue_session(conn, account_id)
    with TestClient(app) as client:
        assert client.post('/api/v1/auth/change-password', headers=headers(token), json={'current_password': 'incorrect', 'password': NEW_PASSWORD}).status_code == 401
        assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 200
        response = client.post('/api/v1/auth/change-password', headers=headers(token), json={'current_password': PASSWORD, 'password': NEW_PASSWORD})
        assert response.status_code == 200
        current = response.json()['token']
        assert current not in (token, second)
        assert response.json()['user']['has_password']
        for previous in (token, second):
            assert client.get('/api/v1/auth/me', headers=headers(previous)).status_code == 401
        assert client.get('/api/v1/auth/me', headers=headers(current)).status_code == 200


def test_oauth_only_password_requires_recent_authentication(secure_auth):
    account_id, token = seed_account(password='')
    with transaction() as conn:
        conn.execute('UPDATE account_sessions SET authenticated_at=? WHERE account_id=?', (time.time() - 601, account_id))
    with TestClient(app) as client:
        assert client.post('/api/v1/auth/change-password', headers=headers(token), json={'password': NEW_PASSWORD}).status_code == 403
        with transaction() as conn:
            conn.execute('UPDATE account_sessions SET authenticated_at=? WHERE account_id=?', (time.time(), account_id))
        response = client.post('/api/v1/auth/change-password', headers=headers(token), json={'password': NEW_PASSWORD})
        assert response.status_code == 200 and response.json()['user']['has_password']


@pytest.mark.asyncio
async def test_login_cannot_mint_session_after_password_changes_during_derivation(secure_auth, monkeypatch):
    account_id, _ = seed_account()
    original_hash_work = accounts.hash_work
    replacement = accounts.password_hash(NEW_PASSWORD)
    async def raced_derivation(function, *args):
        result = await original_hash_work(function, *args)
        with transaction() as conn:
            conn.execute('UPDATE accounts SET password_hash=? WHERE account_id=?', (replacement, account_id))
            accounts.revoke_sessions(conn, account_id)
        return result
    monkeypatch.setattr(accounts, 'hash_work', raced_derivation)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.post('/api/v1/auth/login', json={'email': 'researcher@example.org', 'password': PASSWORD})
    assert response.status_code == 401
    assert not get_connection().execute('SELECT 1 FROM account_sessions').fetchone()


def test_duplicate_registration_cannot_overwrite_verified_account(secure_auth):
    account_id, token = seed_account()
    with TestClient(app) as client:
        result = client.post('/api/v1/auth/register', json={'full_name': 'Attacker', 'email': 'researcher@example.org', 'password': NEW_PASSWORD})
        assert result.status_code == 200
        assert client.get('/api/v1/auth/me', headers=headers(token)).json()['full_name'] == 'Researcher'
        assert client.post('/api/v1/auth/login', json={'email': 'researcher@example.org', 'password': NEW_PASSWORD}).status_code == 401
    row = get_connection().execute('SELECT * FROM accounts WHERE account_id=?', (account_id,)).fetchone()
    assert accounts.password_matches(PASSWORD, row['password_hash'])
    assert not secure_auth


def test_security_routes_do_not_cache_credentials_and_logout_revokes_link_state(secure_auth):
    account_id, token = seed_account()
    with transaction() as conn:
        conn.execute('INSERT INTO oauth_states(state_hash,owner_id,session_hash,provider,redirect_uri,verifier,expires_at) VALUES (?,?,?,?,?,?,?)',
                     ('pending', account_id, accounts.digest(token), 'github', 'http://localhost:5173/', 'secret', time.time() + 600))
    with TestClient(app) as client:
        response = client.get('/api/v1/auth/me', headers=headers(token))
        assert 'no-store' in response.headers['cache-control']
        assert response.headers['referrer-policy'] == 'no-referrer'
        assert response.headers['x-content-type-options'] == 'nosniff'
        assert client.post('/api/v1/auth/signout', headers=headers(token)).status_code == 200
        assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 401
    assert not get_connection().execute('SELECT 1 FROM oauth_states').fetchone()


@pytest.fixture(scope='module')
def signing_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid='test-security-key', alg='RS256', use='sig')
    return key, jwk


async def google_claims(signing_key, monkeypatch, **changes):
    key, jwk = signing_key
    claims = dict(sub='google-stable-subject', iss='https://accounts.google.com', aud='client',
                  iat=int(time.time()), exp=int(time.time()) + 300, nonce='expected-nonce',
                  email='researcher@gmail.com', email_verified=True, name='Researcher')
    claims.update(changes)
    encoded = jwt.encode(claims, key, algorithm='RS256', headers={'kid': jwk['kid']})
    monkeypatch.setattr(auth, '_jwks_cache', {'keys': [jwk], 'expires_at': time.time() + 600})
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(500))) as client:
        return await auth.google_identity(client, {'id_token': encoded, 'access_token': 'upstream-secret'}, 'client', 'expected-nonce')


@pytest.mark.asyncio
@pytest.mark.parametrize('changes', [dict(aud='other-client'), dict(iss='https://evil.example'),
                                      dict(nonce='wrong'), dict(exp=int(time.time()) - 100),
                                      dict(azp='other-client'), dict(at_hash='invalid'),
                                      dict(aud=['client', 'another'])])
async def test_google_oidc_rejects_invalid_token_bindings(signing_key, monkeypatch, changes):
    with pytest.raises((ValueError, jwt.PyJWTError)):
        await google_claims(signing_key, monkeypatch, **changes)


@pytest.mark.asyncio
@pytest.mark.parametrize('changes,trusted', [({}, True), (dict(email_verified=False), False),
    (dict(email='researcher@thirdparty.org'), False),
    (dict(email='researcher@university.edu', hd='university.edu'), True),
    (dict(email='researcher@university.edu', hd='different.edu'), False)])
async def test_google_email_trust_requires_authoritative_verified_domain(signing_key, monkeypatch, changes, trusted):
    info = await google_claims(signing_key, monkeypatch, **changes)
    assert info['trusted'] is trusted
    assert info['subject'] == 'google-stable-subject'


def test_production_settings_reject_disabled_authentication_and_insecure_urls():
    common = dict(app=AppConfig(environment='production'),
                  auth_public_base_url='https://api.semagist.example', auth_frontend_url='https://semagist.example',
                  auth_redirect_uris=['https://semagist.example/'])
    assert Settings(**common, auth_required=True).auth_required
    with pytest.raises(ValueError, match='AUTH_REQUIRED'):
        Settings(**common, auth_required=False)
    with pytest.raises(ValueError, match='HTTPS'):
        Settings(**(common | dict(auth_frontend_url='http://semagist.example')), auth_required=True)


def oauth_ticket(*, intent='login', owner='', session_token='', email='oauth@example.org', trusted=True,
                 subject='github-subject', expires_at=None):
    """Seed only the post-provider ticket boundary, never bypass application auth."""
    ticket, nonce, state = secrets.token_urlsafe(32), secrets.token_urlsafe(36), secrets.token_urlsafe(32)
    info = dict(provider='github', subject=subject, name='OAuth Researcher', email=email, trusted=trusted)
    with transaction() as conn:
        conn.execute('INSERT INTO oauth_states(state_hash,owner_id,session_hash,provider,redirect_uri,verifier,expires_at,ticket_hash,identity_json,client_nonce_hash,intent) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                     (accounts.digest(state), owner, accounts.digest(session_token) if session_token else '',
                      'github', 'http://localhost:5173/', '', expires_at or time.time() + 120,
                      accounts.digest(ticket), json.dumps(info), accounts.digest(nonce), intent))
    return dict(ticket=ticket, client_nonce=nonce)


def test_trusted_oauth_email_collision_never_implicitly_links_accounts(secure_auth):
    account_id, token = seed_account()
    payload = oauth_ticket(email='researcher@example.org', trusted=True)
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/complete', json=payload)
        assert response.status_code == 409
        assert 'link' in response.json()['detail'].lower()
        assert client.get('/api/v1/auth/me', headers=headers(token)).json()['id'] == account_id
    assert get_connection().execute('SELECT COUNT(*) FROM accounts').fetchone()[0] == 1
    assert not get_connection().execute('SELECT 1 FROM identities').fetchone()
    assert get_connection().execute('SELECT COUNT(*) FROM account_sessions').fetchone()[0] == 1


def test_link_completion_requires_original_active_bearer_and_is_single_use(secure_auth):
    account_id, token = seed_account()
    other_id, other_token = seed_account('other@example.org')
    payload = oauth_ticket(intent='link', owner=account_id, session_token=token)
    with TestClient(app) as client:
        assert client.post('/api/v1/auth/complete', json=payload).status_code == 401
        assert client.post('/api/v1/auth/complete', json=payload, headers=headers(other_token)).status_code == 401
        with transaction() as conn:
            conn.execute('UPDATE account_sessions SET expires_at=? WHERE token_hash=?', (time.time() - 1, accounts.digest(token)))
        assert client.post('/api/v1/auth/complete', json=payload, headers=headers(token)).status_code == 401
        assert not get_connection().execute('SELECT 1 FROM identities').fetchone()
        with transaction() as conn:
            conn.execute('UPDATE account_sessions SET expires_at=? WHERE token_hash=?', (time.time() + 600, accounts.digest(token)))
        response = client.post('/api/v1/auth/complete', json=payload, headers=headers(token))
        assert response.status_code == 200
        current = response.json()['token']
        assert response.json()['user']['id'] == account_id
        assert response.json()['user']['providers'] == ['github']
        assert current != token
        assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 401
        assert client.get('/api/v1/auth/me', headers=headers(current)).status_code == 200
        assert client.get('/api/v1/auth/me', headers=headers(other_token)).json()['id'] == other_id
        assert client.post('/api/v1/auth/complete', json=payload, headers=headers(current)).status_code == 400


def test_link_start_requires_recent_auth_and_validates_redirect_origin_and_pkce(secure_auth, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    account_id, token = seed_account()
    monkeypatch.setattr(get_settings(), 'github_client_id', 'client')
    monkeypatch.setattr(get_settings(), 'github_client_secret', 'secret')
    body = dict(redirect_uri='http://localhost:5173/', client_nonce='a' * 48, intent='link')
    origin_headers = headers(token) | {'Origin': 'http://localhost:5173'}
    with transaction() as conn:
        conn.execute('UPDATE account_sessions SET authenticated_at=? WHERE account_id=?', (time.time() - 601, account_id))
    with TestClient(app) as client:
        assert client.post('/api/v1/auth/github/start', json=body, headers={'Origin': 'http://localhost:5173'}).status_code == 401
        assert client.post('/api/v1/auth/github/start', json=body, headers=origin_headers).status_code == 403
        assert client.post('/api/v1/auth/reauthenticate', json={'password': PASSWORD}, headers=headers(token)).status_code == 200
        for redirect in ['https://attacker.example/', 'http://localhost:5173/?next=https://attacker.example', 'http://localhost:5173/#fragment']:
            assert client.post('/api/v1/auth/github/start', json=body | dict(redirect_uri=redirect), headers=origin_headers).status_code == 400
        assert client.post('/api/v1/auth/github/start', json=body, headers=headers(token) | {'Origin': 'https://attacker.example'}).status_code == 400
        assert client.post('/api/v1/auth/github/start', json=body | dict(client_nonce='short'), headers=origin_headers).status_code == 422
        response = client.post('/api/v1/auth/github/start', json=body, headers=origin_headers)
        assert response.status_code == 200
        started = response.json()
        params = parse_qs(urlsplit(started['authorization_url']).query)
        assert params['code_challenge_method'] == ['S256']
        assert len(params['code_challenge'][0]) == 43
        assert params['state'] == [started['state']]
        row = get_connection().execute('SELECT * FROM oauth_states WHERE state_hash=?', (accounts.digest(started['state']),)).fetchone()
        expected = base64.urlsafe_b64encode(hashlib.sha256(row['verifier'].encode()).digest()).decode().rstrip('=')
        assert params['code_challenge'] == [expected]
        assert row['session_hash'] == accounts.digest(token)
        assert client.get('/api/v1/auth/github/callback', params=dict(state='wrong', error='access_denied')).status_code == 400
        cancelled = client.get('/api/v1/auth/github/callback', params=dict(state=started['state'], error='access_denied'), follow_redirects=False)
        assert cancelled.status_code == 303 and '#state=' in cancelled.headers['location']
        assert client.get('/api/v1/auth/github/callback', params=dict(state=started['state'], error='access_denied')).status_code == 400


@pytest.mark.parametrize('same_owner', [False, True])
def test_linked_provider_cannot_move_owners_and_same_owner_is_idempotent(secure_auth, same_owner):
    account_id, token = seed_account()
    other_id, _ = seed_account('other@example.org')
    owner = account_id if same_owner else other_id
    with transaction() as conn:
        conn.execute('INSERT INTO identities(provider,subject,owner_id,display_name) VALUES (?,?,?,?)', ('github', 'already-linked', owner, 'Researcher'))
    payload = oauth_ticket(intent='link', owner=account_id, session_token=token, subject='already-linked')
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/complete', json=payload, headers=headers(token))
        assert response.status_code == (200 if same_owner else 409)
        if same_owner:
            assert response.json()['user']['id'] == account_id
        else:
            assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 200
    row = get_connection().execute('SELECT * FROM identities').fetchone()
    assert row['owner_id'] == owner
    assert get_connection().execute('SELECT COUNT(*) FROM identities').fetchone()[0] == 1


@pytest.mark.parametrize('same_owner', [False, True])
def test_untrusted_link_otp_handles_identity_claim_race_without_moving_ownership(secure_auth, same_owner):
    account_id, token = seed_account()
    other_id, _ = seed_account('other@example.org')
    payload = oauth_ticket(intent='link', owner=account_id, session_token=token,
                           subject='pending-identity', email='untrusted-address@example.org', trusted=False)
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/complete', json=payload, headers=headers(token))
        assert response.status_code == 200
        challenge = response.json()
        assert challenge['verification_required'] is True and 'token' not in challenge
        assert challenge['email'] == 'researcher@example.org'
        message = next(row for row in secure_auth if row[0] == 'verification')
        assert message[1] == 'researcher@example.org'
        code = message[2]['code']
        owner = account_id if same_owner else other_id
        with transaction() as conn:
            conn.execute('INSERT INTO identities(provider,subject,owner_id,display_name) VALUES (?,?,?,?)', ('github', 'pending-identity', owner, 'Researcher'))
        response = client.post('/api/v1/auth/verify', json=dict(registration_id=challenge['registration_id'], code=code))
        assert response.status_code == (200 if same_owner else 409)
        if same_owner:
            assert response.json()['user']['id'] == account_id and response.json()['token'] != token
        else:
            assert client.get('/api/v1/auth/me', headers=headers(token)).status_code == 200
        row = get_connection().execute('SELECT owner_id FROM identities WHERE subject=?', ('pending-identity',)).fetchone()
        assert row['owner_id'] == owner


def test_browser_nonce_and_ticket_expiry_prevent_stolen_callback_completion(secure_auth):
    payload = oauth_ticket()
    with TestClient(app) as client:
        wrong_nonce = payload | dict(client_nonce='stolen-ticket-but-wrong-browser-secret-' + 'a' * 43)
        assert client.post('/api/v1/auth/complete', json=wrong_nonce).status_code == 400
        assert not get_connection().execute('SELECT 1 FROM accounts').fetchone()
        with transaction() as conn:
            conn.execute('UPDATE oauth_states SET expires_at=?', (time.time() - 1,))
        assert client.post('/api/v1/auth/complete', json=payload).status_code == 400
        assert not get_connection().execute('SELECT 1 FROM accounts').fetchone()


@pytest.mark.parametrize('attempts', [0, 5])
def test_resend_delivery_failure_preserves_prior_code_and_attempt_limit(secure_auth, monkeypatch, attempts):
    account_id, _ = seed_account()
    with transaction() as conn:
        registration_id, code = accounts.create_challenge(conn, account_id, 'researcher@example.org')
        conn.execute('UPDATE email_verifications SET sent_at=?,attempts=?', (time.time() - 61, attempts))
        original = dict(conn.execute('SELECT * FROM email_verifications').fetchone())
    def failure(*args, **kwargs):
        raise HTTPException(503, 'SMTP unavailable')
    monkeypatch.setattr(accounts, 'deliver_code', failure)
    with TestClient(app) as client:
        response = client.post('/api/v1/auth/resend', json=dict(registration_id=registration_id))
        assert response.status_code == 503
        restored = get_connection().execute('SELECT * FROM email_verifications').fetchone()
        assert restored['code_hash'] == original['code_hash']
        assert restored['expires_at'] == original['expires_at']
        assert restored['attempts'] == attempts
        response = client.post('/api/v1/auth/verify', json=dict(registration_id=registration_id, code=code))
        assert response.status_code == (400 if attempts else 200)
