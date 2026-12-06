"""Real signed OIDC fixtures, provider-bound OAuth, and verified account integration."""
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from backend.app.core.config import get_settings
from backend.app.core.db import get_connection
from backend.app.main import app
from backend.app.routes import auth

ORIGIN = 'http://localhost:5173'
REDIRECT = ORIGIN + '/'
NONCE = 'browser-secret-' + 'a' * 43
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWK = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())) | {'kid': 'test-key', 'alg': 'RS256', 'use': 'sig'}


def provider_transport(monkeypatch, *, provider='google', email='researcher@gmail.com', trusted=True, subject='stable-subject', bad_claim=None):
    settings = get_settings()
    monkeypatch.setattr(settings, 'auth_required', True)
    monkeypatch.setattr(settings, provider + '_client_id', 'client')
    monkeypatch.setattr(settings, provider + '_client_secret', 'secret')
    real_client = httpx.AsyncClient
    auth._jwks_cache.update(keys=[], expires_at=0)
    def upstream(request):
        if request.method == 'POST':
            form = parse_qs(request.content.decode())
            assert form['code_verifier'] and form['client_secret'] == ['secret']
            claims = dict(iss='https://accounts.google.com', aud='client', sub=subject,
                          iat=int(time.time()), exp=int(time.time()) + 600, email=email, email_verified=trusted,
                          nonce=get_connection().execute('SELECT oidc_nonce FROM oauth_states ORDER BY expires_at DESC LIMIT 1').fetchone()[0], name='Test Researcher')
            if bad_claim:
                claims.update(bad_claim)
            return httpx.Response(200, json={'access_token': 'upstream-private', 'id_token': jwt.encode(claims, KEY, algorithm='RS256', headers={'kid': 'test-key'})})
        if str(request.url) == auth._JWKS_URL:
            return httpx.Response(200, json={'keys': [JWK]})
        assert request.headers['authorization'] == 'Bearer upstream-private'
        if request.url.path == '/user/emails':
            return httpx.Response(200, json=[dict(email=email, primary=True, verified=trusted)] if email else [])
        return httpx.Response(200, json={'id': subject, 'login': 'researcher', 'name': 'Test Researcher'})
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(upstream), **kw))
    return real_client


async def begin(client, provider, *, intent='login', headers=None, nonce=NONCE):
    response = await client.post(f'/api/v1/auth/{provider}/start', headers={'Origin': ORIGIN, **(headers or {})},
                                 json=dict(redirect_uri=REDIRECT, client_nonce=nonce, intent=intent))
    assert response.status_code == 200, response.text
    return response.json()


async def browser_ticket(client, provider, started):
    response = await client.get(f'/api/v1/auth/{provider}/callback', params=dict(state=started['state'], code='provider-code'))
    assert response.status_code == 303, response.text
    assert 'no-store' in response.headers['cache-control']
    assert 'upstream-private' not in response.headers['location']
    return parse_qs(urlsplit(response.headers['location']).fragment)


@pytest.mark.asyncio
@pytest.mark.parametrize('provider', ['google', 'github'])
async def test_oauth_creates_verified_account_bound_to_browser_and_provider(provider, monkeypatch):
    real_client = provider_transport(monkeypatch, provider=provider)
    async with real_client(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        assert (await client.post('/api/v1/auth/' + provider + '/start', headers={'Origin': ORIGIN}, json=dict(redirect_uri='https://attacker.test', client_nonce=NONCE))).status_code == 400
        started = await begin(client, provider)
        params = parse_qs(urlsplit(started['authorization_url']).query)
        assert params['code_challenge_method'] == ['S256']
        assert len(params['code_challenge'][0]) == 43
        if provider == 'google':
            assert params['scope'] == ['openid email profile'] and params['nonce']
        assert (await client.get(f'/api/v1/auth/{provider}/callback', params=dict(state='invalid', code='x'))).status_code == 400
        callback = await browser_ticket(client, provider, started)
        ticket = callback['oauth_ticket'][0]
        assert not get_connection().execute('SELECT 1 FROM account_sessions').fetchone()
        assert (await client.get(f'/api/v1/auth/{provider}/callback', params=dict(state=started['state'], code='again'))).status_code == 400
        assert (await client.post('/api/v1/auth/complete', json=dict(ticket=ticket, client_nonce='b' * 48))).status_code == 400
        result = await client.post('/api/v1/auth/complete', json=dict(ticket=ticket, client_nonce=NONCE))
        assert result.status_code == 200, result.text
        session = result.json()
        assert session['user']['email'] == 'researcher@gmail.com'
        assert session['user']['onboarding_required'] and not session['user']['has_password']
        assert session['user']['providers'] == [provider]
        assert (await client.post('/api/v1/auth/complete', json=dict(ticket=ticket, client_nonce=NONCE))).status_code == 400
        headers = {'Authorization': 'Bearer ' + session['token']}
        assert (await client.get('/api/v1/auth/me', headers=headers)).status_code == 200
        updated = await client.put('/api/v1/auth/me', headers=headers, json=dict(full_name='Test Researcher', research_interests='Retrieval and RAG'))
        assert updated.status_code == 200 and not updated.json()['onboarding_required']
        started = await begin(client, provider)
        callback = await browser_ticket(client, provider, started)
        second = (await client.post('/api/v1/auth/complete', json=dict(ticket=callback['oauth_ticket'][0], client_nonce=NONCE))).json()
        assert second['user']['id'] == session['user']['id']
        assert second['token'] != session['token']
        assert (await client.post('/api/v1/auth/logout', headers={'Authorization': 'bearer ' + second['token']})).status_code == 200
        assert (await client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer ' + second['token']})).status_code == 401
        assert (await client.get('/api/v1/auth/me', headers=headers)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize('provider', ['google', 'github'])
async def test_email_and_oauth_alias_cannot_receive_welcome_or_gift_twice(provider, monkeypatch):
    from backend.app.entitlements import save_campaign
    from backend.app.routes.credits import CampaignInput
    real_client = provider_transport(monkeypatch, provider=provider,
                                     email='researchname+oauth@gmail.com', subject='oauth-alias')
    sent = []
    monkeypatch.setattr('backend.app.routes.accounts.deliver_code', lambda email, code: sent.append(code))
    async with real_client(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        payload = dict(email='research.name+email@gmail.com', full_name='Researcher',
                       research_interests='AI', password='a long research passphrase')
        registered = await client.post('/api/v1/auth/register', json=payload)
        assert registered.status_code == 200
        verified = await client.post('/api/v1/auth/verify', json=dict(
            registration_id=registered.json()['registration_id'], code=sent[-1]))
        assert verified.status_code == 200
        logged_in = await client.post('/api/v1/auth/login', json=dict(email=payload['email'], password=payload['password']))
        assert logged_in.status_code == 200
        first_headers = {'Authorization': 'Bearer ' + logged_in.json()['token']}
        save_campaign('admin', CampaignInput(name='Public', code='PUBLIC'))
        first = await client.post('/api/v1/credits/redeem', headers=first_headers,
                                  json=dict(code='PUBLIC', idempotency_key='first-request'))
        assert first.status_code == 200
        callback = await browser_ticket(client, provider, await begin(client, provider))
        completed = await client.post('/api/v1/auth/complete', json=dict(
            ticket=callback['oauth_ticket'][0], client_nonce=NONCE))
        assert completed.status_code == 200
        second_headers = {'Authorization': 'Bearer ' + completed.json()['token']}
        denied = await client.post('/api/v1/credits/redeem', headers=second_headers,
                                   json=dict(code='PUBLIC', idempotency_key='alias-request'))
        assert denied.status_code == 409
        # Both accounts can still sign in from the same IP; only repeat awards are denied.
        assert (await client.get('/api/v1/auth/me', headers=first_headers)).status_code == 200
        assert (await client.get('/api/v1/auth/me', headers=second_headers)).status_code == 200
        conn = get_connection()
        assert conn.execute("SELECT COUNT(*) FROM credit_lots WHERE source_type='welcome'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM credit_lots WHERE source_type='promo'").fetchone()[0] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('bad_claim', [dict(nonce='attacker'), dict(aud='other-client'), dict(iss='https://evil.test'), dict(exp=1), dict(azp='other-client'), dict(at_hash='incorrect')])
async def test_oidc_rejects_invalid_claims_and_token_binding(bad_claim, monkeypatch):
    real_client = provider_transport(monkeypatch, bad_claim=bad_claim)
    async with real_client(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        callback = await browser_ticket(client, 'google', await begin(client, 'google'))
        assert callback['oauth_error'] == ['provider_failed']
        assert not get_connection().execute('SELECT 1 FROM accounts').fetchone()


@pytest.mark.asyncio
@pytest.mark.parametrize('provider,email,trusted', [('google', 'researcher@example.edu', True), ('github', 'researcher@example.edu', False)])
async def test_untrusted_email_requires_single_use_otp(provider, email, trusted, monkeypatch):
    real_client = provider_transport(monkeypatch, provider=provider, email=email, trusted=trusted)
    sent = []
    monkeypatch.setattr('backend.app.routes.accounts.deliver_code', lambda address, code: sent.append((address, code)))
    async with real_client(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        callback = await browser_ticket(client, provider, await begin(client, provider))
        response = await client.post('/api/v1/auth/complete', json=dict(ticket=callback['oauth_ticket'][0], client_nonce=NONCE))
        assert response.status_code == 200, response.text
        challenge = response.json()
        assert challenge['verification_required'] and 'token' not in challenge
        assert sent[0][0] == email
        assert not get_connection().execute('SELECT 1 FROM account_sessions').fetchone()
        verified = await client.post('/api/v1/auth/verify', json=dict(registration_id=challenge['registration_id'], code=sent[0][1]))
        assert verified.status_code == 200 and verified.json()['token']
        assert (await client.post('/api/v1/auth/verify', json=dict(registration_id=challenge['registration_id'], code=sent[0][1]))).status_code == 400


@pytest.mark.asyncio
async def test_github_private_missing_email_is_collected_and_verified(monkeypatch):
    real_client = provider_transport(monkeypatch, provider='github', email='')
    sent = []
    monkeypatch.setattr('backend.app.routes.accounts.deliver_code', lambda address, code: sent.append((address, code)))
    async with real_client(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        callback = await browser_ticket(client, 'github', await begin(client, 'github'))
        body = dict(ticket=callback['oauth_ticket'][0], client_nonce=NONCE)
        assert (await client.post('/api/v1/auth/complete', json=body)).json()['email_required']
        challenge = await client.post('/api/v1/auth/oauth/email', json=body | dict(email='private@example.edu'))
        assert challenge.status_code == 200 and challenge.json()['verification_required']
        verified = await client.post('/api/v1/auth/verify', json=dict(registration_id=challenge.json()['registration_id'], code=sent[0][1]))
        assert verified.status_code == 200 and verified.json()['user']['email'] == 'private@example.edu'


@pytest.mark.asyncio
async def test_unconfigured_provider_never_fakes_a_login():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        assert (await client.get('/api/v1/auth/providers')).json() == {'google': False, 'github': False}
        assert (await client.post('/api/v1/auth/google/start', headers={'Origin': ORIGIN}, json=dict(redirect_uri=REDIRECT, client_nonce=NONCE))).status_code == 503


@pytest.mark.asyncio
async def test_connected_accounts_always_sign_into_single_unified_account(monkeypatch):
    orig_async_client = httpx.AsyncClient
    # 1. Start by signing in with Google (personal@gmail.com)
    google_transport = provider_transport(monkeypatch, provider='google', email='personal@gmail.com', subject='g-sub-1')
    async with google_transport(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        cb_g = await browser_ticket(client, 'google', await begin(client, 'google'))
        g_res = (await client.post('/api/v1/auth/complete', json=dict(ticket=cb_g['oauth_ticket'][0], client_nonce=NONCE))).json()
        unified_id = g_res['user']['id']
        token = g_res['token']

    # 2. Link GitHub (work@gmail.com) onto that same unified account
    monkeypatch.setattr(httpx, 'AsyncClient', orig_async_client)
    monkeypatch.setattr(get_settings(), 'github_client_id', 'client')
    monkeypatch.setattr(get_settings(), 'github_client_secret', 'secret')
    gh_transport = provider_transport(monkeypatch, provider='github', email='work@gmail.com', subject='gh-sub-1')
    async with gh_transport(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        start_link = await client.post(
            '/api/v1/auth/github/start',
            headers={'Origin': ORIGIN, 'Authorization': 'Bearer ' + token},
            json=dict(redirect_uri=REDIRECT, client_nonce=NONCE, intent='link'),
        )
        assert start_link.status_code == 200
        cb_gh = await browser_ticket(client, 'github', start_link.json())
        linked = await client.post(
            '/api/v1/auth/complete',
            headers={'Authorization': 'Bearer ' + token},
            json=dict(ticket=cb_gh['oauth_ticket'][0], client_nonce=NONCE),
        )
        assert linked.status_code == 200
        linked_data = linked.json()
        assert linked_data['user']['id'] == unified_id
        assert set(linked_data['user']['providers']) == {'google', 'github'}
        connected_emails = {c['email'] for c in linked_data['user']['connected_accounts']}
        assert connected_emails == {'personal@gmail.com', 'work@gmail.com'}
        assert get_connection().execute("SELECT 1 FROM bonus_claims WHERE identity_key='oauth:github:gh-sub-1'").fetchone()
        assert get_connection().execute("SELECT COUNT(*) FROM credit_lots WHERE source_type='welcome'").fetchone()[0] == 1

        # Set a password so email+password login with any connected email also works
        pw_res = await client.post(
            '/api/v1/auth/change-password',
            headers={'Authorization': 'Bearer ' + linked_data['token']},
            json={'current_password': '', 'password': 'SecureUnifiedPassword!99'},
        )
        assert pw_res.status_code == 200

        # 3. Logging in with GitHub resolves into the SAME unified account
        cb_gh2 = await browser_ticket(client, 'github', await begin(client, 'github'))
        login_gh = (await client.post('/api/v1/auth/complete', json=dict(ticket=cb_gh2['oauth_ticket'][0], client_nonce=NONCE))).json()
        assert login_gh['user']['id'] == unified_id

        # 4. Logging in via email+password using either primary or linked verified email resolves to the SAME unified account
        for login_email in ('personal@gmail.com', 'work@gmail.com'):
            login_pw = await client.post('/api/v1/auth/login', json={'email': login_email, 'password': 'SecureUnifiedPassword!99'})
            assert login_pw.status_code == 200
            assert login_pw.json()['user']['id'] == unified_id
