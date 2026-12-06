"""OAuth/OIDC accounts with PKCE, browser-bound tickets and explicit secure linking."""
import asyncio
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, ValidationError
from typing import Literal

from backend.app.core.config import get_settings
from backend.app.core.db import transaction
from backend.app.core.security import get_current_user, get_current_user_allow_password_change
from backend.app.routes.accounts import (
    EmailInput, bearer, challenge_response, create_challenge, digest, ensure_governance,
    fetch_account, flush_email_outbox, issue_session, peer, queue_notification,
    require_recent, send_challenge, throttle, throttle_in_transaction, user,
)

router = APIRouter(prefix='/auth', tags=['oauth'])
PROVIDERS = {
    'google': ('https://accounts.google.com/o/oauth2/v2/auth', 'https://oauth2.googleapis.com/token', 'openid email profile'),
    'github': ('https://github.com/login/oauth/authorize', 'https://github.com/login/oauth/access_token', 'read:user user:email'),
}
_JWKS_URL = 'https://www.googleapis.com/oauth2/v3/certs'
_jwks_cache = {'keys': [], 'expires_at': 0.0}
_jwks_lock = asyncio.Lock()


def credentials(provider):
    if provider not in PROVIDERS:
        raise HTTPException(404, 'Unknown sign-in provider.')
    settings = get_settings()
    client, secret = getattr(settings, provider + '_client_id'), getattr(settings, provider + '_client_secret')
    if not client or not secret:
        raise HTTPException(503, f'{provider.title()} sign-in is not configured on this server yet.')
    url = urlsplit(settings.auth_public_base_url)
    if url.username or url.password or url.query or url.fragment or not url.hostname or not (
        url.scheme == 'https' or (url.scheme == 'http' and settings.app.environment == 'development' and url.hostname in ('localhost', '127.0.0.1', '::1'))
    ):
        raise HTTPException(503, 'Configure a secure public callback URL or a localhost development URL.')
    return client, secret, settings.auth_public_base_url.rstrip('/') + '/api/v1/auth/' + provider + '/callback'


@router.get('/providers')
def providers():
    result = {}
    for provider in PROVIDERS:
        try:
            credentials(provider)
            result[provider] = True
        except HTTPException:
            result[provider] = False
    return result


class StartInput(BaseModel):
    redirect_uri: str = Field(max_length=500)
    client_nonce: str = Field(min_length=43, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')
    intent: Literal['login', 'link'] = 'login'


def validate_redirect(value, request):
    settings = get_settings()
    uri = urlsplit(value)
    origin = request.headers.get('origin', '')
    if uri.username or uri.password or uri.query or uri.fragment:
        raise HTTPException(400, 'Invalid sign-in redirect.')
    extension = re.fullmatch(r'https://([a-p]{32})\.chromiumapp\.org/oauth', value)
    if extension:
        expected = 'chrome-extension://' + extension[1]
        if origin == expected and (settings.app.environment == 'development' or expected in settings.cors_allowed_origins):
            return
    if value in settings.auth_redirect_uris and origin == f'{uri.scheme}://{uri.netloc}' and (
        uri.scheme == 'https' or (settings.app.environment == 'development' and uri.scheme == 'http' and uri.hostname in ('localhost', '127.0.0.1', '::1'))
    ):
        return
    raise HTTPException(400, 'The sign-in redirect must exactly match an allowed frontend URL.')


async def current_owner(request, *, allow_pw_change: bool = False):
    token = bearer(request)
    creds = HTTPAuthorizationCredentials(scheme='Bearer', credentials=token)
    if allow_pw_change:
        return await get_current_user_allow_password_change(creds)
    return await get_current_user(creds)


@router.post('/{provider}/start')
async def start(provider: str, value: StartInput, request: Request):
    client, _, callback_url = credentials(provider)
    validate_redirect(value.redirect_uri, request)
    throttle('oauth-start-ip:' + peer(request), 30, 900)
    owner, session_hash = '', ''
    if value.intent == 'link':
        owner = await current_owner(request)
        session_hash = digest(bearer(request))
    state, verifier, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    with transaction() as conn:
        if owner:
            require_recent(conn, request, owner)
        conn.execute('DELETE FROM oauth_states WHERE expires_at<=?', (time.time(),))
        conn.execute('INSERT INTO oauth_states(state_hash,owner_id,session_hash,provider,redirect_uri,verifier,expires_at,client_nonce_hash,oidc_nonce,intent) VALUES (?,?,?,?,?,?,?,?,?,?)',
                     (digest(state), owner, session_hash, provider, value.redirect_uri, verifier, time.time() + 600, digest(value.client_nonce), nonce, value.intent))
    params = dict(client_id=client, redirect_uri=callback_url, response_type='code', scope=PROVIDERS[provider][2],
                  state=state, code_challenge=challenge, code_challenge_method='S256')
    if provider == 'google':
        params.update(nonce=nonce, prompt='select_account')
    return dict(authorization_url=PROVIDERS[provider][0] + '?' + urlencode(params), state=state)


async def google_identity(client_http, tokens, client_id, nonce):
    """Validate Google's signature and every OIDC binding; never use tokeninfo in production."""
    encoded = tokens['id_token']
    header = jwt.get_unverified_header(encoded)
    if header.get('alg') != 'RS256' or not isinstance(header.get('kid'), str):
        raise ValueError('Unsupported ID token')
    async with _jwks_lock:
        keys = _jwks_cache['keys']
        key = next((k for k in keys if k.get('kid') == header['kid']), None)
        if time.time() >= _jwks_cache['expires_at'] or key is None:
            response = await client_http.get(_JWKS_URL)
            response.raise_for_status()
            keys = response.json()['keys']
            if not isinstance(keys, list):
                raise ValueError('Invalid signing keys')
            _jwks_cache.update(keys=keys, expires_at=time.time() + 3600)
            key = next((k for k in keys if k.get('kid') == header['kid']), None)
    if key is None:
        raise ValueError('Unknown signing key')
    claims = jwt.decode(encoded, jwt.PyJWK.from_dict(key).key, algorithms=['RS256'], audience=client_id,
                        issuer=['https://accounts.google.com', 'accounts.google.com'], leeway=30,
                        options={'require': ['exp', 'iat', 'iss', 'aud', 'sub', 'nonce']})
    if not hmac.compare_digest(str(claims['nonce']), nonce) or (claims.get('azp') and claims['azp'] != client_id):
        raise ValueError('Invalid OIDC binding')
    if isinstance(claims['aud'], list) and len(claims['aud']) > 1 and claims.get('azp') != client_id:
        raise ValueError('Missing authorized presenter')
    if claims.get('at_hash'):
        expected = base64.urlsafe_b64encode(hashlib.sha256(tokens['access_token'].encode()).digest()[:16]).decode().rstrip('=')
        if not hmac.compare_digest(claims['at_hash'], expected):
            raise ValueError('Access token binding mismatch')
    email = valid_email(claims.get('email'))
    # Google is authoritative for Gmail and verified Workspace domains only.
    domain = email.rsplit('@', 1)[-1] if email else ''
    trusted = claims.get('email_verified') is True and bool(email) and (
        domain in ('gmail.com', 'googlemail.com') or (bool(claims.get('hd')) and domain == claims['hd'].lower()))
    return identity('google', claims['sub'], claims.get('name', ''), email, trusted)


def valid_email(value):
    try:
        return EmailInput(email=value).email
    except (ValidationError, TypeError):
        return ''


def identity(provider, subject, name, email, trusted):
    if not isinstance(subject, (str, int)) or isinstance(subject, bool) or not str(subject).strip():
        raise ValueError('Missing stable provider subject')
    if not isinstance(name, str):
        name = ''
    return dict(provider=provider, subject=str(subject).strip(), name=name.strip()[:100], email=email, trusted=trusted)


async def github_identity(client_http, tokens):
    headers = {'Authorization': 'Bearer ' + tokens['access_token'], 'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}
    response = await client_http.get('https://api.github.com/user', headers=headers)
    response.raise_for_status()
    profile = response.json()
    response = await client_http.get('https://api.github.com/user/emails', headers=headers)
    response.raise_for_status()
    addresses = response.json()
    if not isinstance(addresses, list):
        raise ValueError('Invalid email response')
    valid = [r for r in addresses if isinstance(r, dict) and valid_email(r.get('email'))]
    valid.sort(key=lambda r: (r.get('verified') is True, r.get('primary') is True), reverse=True)
    address = valid[0] if valid else {}
    return identity('github', profile['id'], profile.get('name') or profile.get('login') or '',
                    valid_email(address.get('email')), address.get('verified') is True)


def redirect_result(row, state, **values):
    # Fragments keep one-use browser tickets out of request logs and referrer headers.
    return RedirectResponse(row['redirect_uri'] + '#' + urlencode(dict(state=state, **values)),
                            status_code=303, headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


@router.get('/{provider}/callback')
async def callback(provider: str, request: Request, state: str = '', code: str = '', error: str = ''):
    client_id, secret, callback_url = credentials(provider)
    if len(state) > 128 or len(code) > 4096:
        raise HTTPException(400, 'Invalid sign-in response.')
    throttle('oauth-callback-ip:' + peer(request), 60, 900)
    with transaction() as conn:
        row = conn.execute('SELECT * FROM oauth_states WHERE state_hash=? AND provider=? AND expires_at>?', (digest(state), provider, time.time())).fetchone()
        if not row or not row['verifier']:
            raise HTTPException(400, 'Sign-in expired or was already used. Please try again.')
        conn.execute("UPDATE oauth_states SET verifier='' WHERE state_hash=?", (row['state_hash'],))
    if error or not code:
        return redirect_result(row, state, oauth_error='cancelled')
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client_http:
            response = await client_http.post(PROVIDERS[provider][1], data=dict(client_id=client_id, client_secret=secret,
                code=code, redirect_uri=callback_url, grant_type='authorization_code', code_verifier=row['verifier']), headers={'Accept': 'application/json'})
            response.raise_for_status()
            tokens = response.json()
            if not isinstance(tokens.get('access_token'), str) or not tokens['access_token']:
                raise ValueError('Missing access token')
            result = await google_identity(client_http, tokens, client_id, row['oidc_nonce']) if provider == 'google' else await github_identity(client_http, tokens)
    except (httpx.HTTPError, KeyError, ValueError, TypeError, jwt.PyJWTError):
        return redirect_result(row, state, oauth_error='provider_failed')
    ticket = secrets.token_urlsafe(32)
    with transaction() as conn:
        conn.execute('UPDATE oauth_states SET ticket_hash=?,identity_json=?,expires_at=? WHERE state_hash=?',
                     (digest(ticket), json.dumps(result), time.time() + 120, row['state_hash']))
    return redirect_result(row, state, oauth_ticket=ticket)


class CompleteInput(BaseModel):
    ticket: str = Field(min_length=40, max_length=128)
    client_nonce: str = Field(min_length=43, max_length=128)


class OAuthEmailInput(CompleteInput, EmailInput):
    pass


def claim_ticket(conn, value):
    row = conn.execute('SELECT * FROM oauth_states WHERE ticket_hash=? AND expires_at>?', (digest(value.ticket), time.time())).fetchone()
    if not row or not row['identity_json'] or not hmac.compare_digest(row['client_nonce_hash'], digest(value.client_nonce)):
        raise HTTPException(400, 'Invalid or expired sign-in ticket. Please try again.')
    return row


async def finish_oauth(value, request, tasks, email=None):
    throttle('oauth-complete-ip:' + peer(request), 30, 900)
    from backend.app.entitlements import prepare_signup, claim_welcome, settings as entitlement_settings
    challenge = None
    state_hash_to_delete = None
    with transaction() as conn:
        row = claim_ticket(conn, value)
        state_hash_to_delete = row['state_hash']
        info = json.loads(row['identity_json'])
        if email is not None:
            # A caller-supplied address always needs an OTP, irrespective of provider claims.
            if info['email'] or row['intent'] == 'link':
                raise HTTPException(400, 'This sign-in already has an email address.')
            info.update(email=email, trusted=False)
        existing_identity = conn.execute('SELECT owner_id FROM identities WHERE provider=? AND subject=?', (info['provider'], info['subject'])).fetchone()
        if row['intent'] == 'link':
            if digest(bearer(request)) != row['session_hash']:
                raise HTTPException(401, 'Use the signed-in account that started linking.')
            session = conn.execute('SELECT * FROM account_sessions WHERE token_hash=? AND account_id=? AND expires_at>?',
                                   (row['session_hash'], row['owner_id'], time.time())).fetchone()
            if not session:
                raise HTTPException(401, 'Sign in again before linking this account.')
            account = fetch_account(conn, account_id=row['owner_id'])
            if not account or not account['verified'] or not account['is_active']:
                raise HTTPException(401, 'Sign in again before linking this account.')
            if existing_identity and existing_identity['owner_id'] != account['account_id']:
                other = fetch_account(conn, account_id=existing_identity['owner_id'])
                if other and other['verified']:
                    raise HTTPException(409, 'This provider is already linked to another Semagist account.')
                # Reclaim unverified abandoned draft identity safely.
                conn.execute('DELETE FROM identities WHERE provider=? AND subject=?', (info['provider'], info['subject']))
                if other and not other['verified']:
                    conn.execute('DELETE FROM accounts WHERE account_id=? AND verified=0', (other['account_id'],))
                existing_identity = None
            if not existing_identity and not info['trusted']:
                context = dict(oauth=True, intent='link', session_hash=row['session_hash'], **info)
                registration_id, code = create_challenge(conn, account['account_id'], account['email'], context)
                challenge = (registration_id, account['email'], code)
            elif not existing_identity:
                conn.execute('INSERT INTO identities(provider,subject,owner_id,display_name,email) VALUES (?,?,?,?,?)',
                             (info['provider'], info['subject'], account['account_id'], info['name'], info.get('email', '')))
            else:
                conn.execute('UPDATE identities SET display_name=?, email=? WHERE provider=? AND subject=?',
                             (info['name'], info.get('email', ''), info['provider'], info['subject']))
        else:
            if existing_identity:
                conn.execute('UPDATE identities SET display_name=?, email=? WHERE provider=? AND subject=?',
                             (info['name'], info.get('email', ''), info['provider'], info['subject']))
                account = fetch_account(conn, account_id=existing_identity['owner_id'])
                if account and not account['is_active']:
                    raise HTTPException(403, 'This account has been suspended. Contact an administrator.')
                # Preserve legacy research identities. Upgrade only after verified email proof.
                if not account:
                    if not info['email']:
                        return dict(email_required=True, oauth_ticket=value.ticket)
                    conflict = conn.execute('SELECT account_id, verified FROM accounts WHERE email=?', (info['email'],)).fetchone()
                    if conflict and conflict['verified']:
                        raise HTTPException(409, 'Sign in with your existing Semagist account, then link this provider in Account settings.')
                    if conflict and not conflict['verified']:
                        conn.execute('DELETE FROM accounts WHERE account_id=? AND verified=0', (conflict['account_id'],))
                    config = entitlement_settings(conn)
                    throttle_in_transaction(conn, 'register-ip:' + peer(request), config['signup_ip_limit'], config['signup_window_seconds'])
                    now = time.time()
                    conn.execute(
                        'INSERT INTO accounts(account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                        (existing_identity['owner_id'], info['email'], '', info['name'], '', '', '', int(info['trusted']), now),
                    )
                    ensure_governance(conn, existing_identity['owner_id'], registration_method=info['provider'], last_active_at=now)
                    prepare_signup(conn, existing_identity['owner_id'], info['email'])
                    account = fetch_account(conn, account_id=existing_identity['owner_id'])
                    if info['trusted']:
                        queue_notification(conn, 'welcome', account)
                elif not account['verified'] and info['trusted'] and info['email']:
                    conn.execute('UPDATE accounts SET verified=1 WHERE account_id=?', (account['account_id'],))
                    ensure_governance(conn, account['account_id'], registration_method=info['provider'], last_active_at=time.time())
                    account = fetch_account(conn, account_id=account['account_id'])
                    queue_notification(conn, 'welcome', account)
            else:
                if not info['email']:
                    return dict(email_required=True, oauth_ticket=value.ticket)
                conflict = conn.execute('SELECT account_id, verified FROM accounts WHERE email=?', (info['email'],)).fetchone()
                if conflict and conflict['verified']:
                    raise HTTPException(409, 'Sign in with your existing Semagist account, then link this provider in Account settings.')
                if conflict and not conflict['verified']:
                    conn.execute('DELETE FROM identities WHERE owner_id=?', (conflict['account_id'],))
                    conn.execute('DELETE FROM accounts WHERE account_id=? AND verified=0', (conflict['account_id'],))
                account_id = 'acct_' + secrets.token_hex(16)
                config = entitlement_settings(conn)
                throttle_in_transaction(conn, 'register-ip:' + peer(request), config['signup_ip_limit'], config['signup_window_seconds'])
                now = time.time()
                conn.execute(
                    'INSERT INTO accounts(account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                    (account_id, info['email'], '', info['name'], '', '', '', int(info['trusted']), now),
                )
                conn.execute('INSERT INTO identities(provider,subject,owner_id,display_name,email) VALUES (?,?,?,?,?)',
                             (info['provider'], info['subject'], account_id, info['name'], info.get('email', '')))
                conn.execute('INSERT INTO profiles(owner_id,name) VALUES (?,?) ON CONFLICT(owner_id) DO NOTHING', (account_id, info['name']))
                ensure_governance(conn, account_id, registration_method=info['provider'], last_active_at=now)
                prepare_signup(conn, account_id, info['email'])
                account = fetch_account(conn, account_id=account_id)
                if info['trusted']:
                    queue_notification(conn, 'welcome', account)
            if not account['verified']:
                registration_id, code = create_challenge(conn, account['account_id'], account['email'], dict(oauth=True, provider=info['provider']))
                challenge = (registration_id, account['email'], code)
        if not challenge:
            if info['trusted']:
                conn.execute('UPDATE identities SET verified=1 WHERE owner_id=? AND provider=? AND subject=?', (account['account_id'], info['provider'], info['subject']))
            claim_welcome(conn, account['account_id'])
            conn.execute('DELETE FROM oauth_states WHERE state_hash=?', (state_hash_to_delete,))
            if row['intent'] == 'link':
                conn.execute('DELETE FROM sessions WHERE token_hash=?', (row['session_hash'],))
                conn.execute('DELETE FROM account_sessions WHERE token_hash=?', (row['session_hash'],))
            token = issue_session(conn, account['account_id'])
            ensure_governance(conn, account['account_id'], last_active_at=time.time())
            account = fetch_account(conn, account_id=account['account_id'])
    if challenge:
        registration_id, challenge_email, code = challenge
        await send_challenge(registration_id, challenge_email, code)
        with transaction() as conn:
            conn.execute('DELETE FROM oauth_states WHERE state_hash=?', (state_hash_to_delete,))
        return dict(verification_required=True, **challenge_response(registration_id, challenge_email))
    tasks.add_task(flush_email_outbox)
    return dict(token=token, user=user(account))


@router.post('/complete')
async def complete(value: CompleteInput, request: Request, tasks: BackgroundTasks):
    return await finish_oauth(value, request, tasks)


@router.post('/oauth/email')
async def oauth_email(value: OAuthEmailInput, request: Request, tasks: BackgroundTasks):
    throttle('oauth-email:' + digest(value.email), 5, 3600)
    return await finish_oauth(value, request, tasks, value.email)


@router.post('/logout')
async def logout(request: Request):
    from backend.app.routes.accounts import signout
    owner = await current_owner(request, allow_pw_change=True)
    return signout(request, owner)
