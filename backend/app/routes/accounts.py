"""Verified accounts, bounded challenges, password recovery, Argon2id/PBKDF2 hashing, and revocable sessions."""
import asyncio
import hashlib
import hmac
import json
import math
import logging
import re
import secrets
import time

from datetime import datetime, timezone
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.core.config import get_settings, resolve_client_ip
from backend.app.core.db import get_connection, transaction
from backend.app.core.turnstile import turnstile_public_config, verify_turnstile
from backend.app.core.security import (
    get_current_user,
    get_current_user_allow_password_change,
)

router = APIRouter(prefix='/auth', tags=['accounts'])
logger = logging.getLogger(__name__)
_HASH_SLOTS = asyncio.Semaphore(2)
_ARGON2 = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16, type=Type.ID)
ITERATIONS = 600_000
RESET_SECONDS = 1800
RECENT_AUTH_SECONDS = 600
NAME_CHANGE_COOLDOWN_SECONDS = 30 * 86400
DUMMY_HASH = f'pbkdf2_sha256${ITERATIONS}$' + '00' * 24 + '$' + '00' * 32


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def argon2id_hash(password: str) -> str:
    return _ARGON2.hash(password)


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(24)
    value = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f'pbkdf2_sha256${ITERATIONS}${salt}${value}'


def password_matches(password: str, encoded: str) -> bool:
    if not isinstance(encoded, str) or not encoded:
        return False
    if encoded.startswith('$argon2'):
        try:
            return bool(_ARGON2.verify(encoded, password))
        except (VerifyMismatchError, VerificationError, InvalidHashError, ValueError, TypeError):
            return False
    try:
        algorithm, rounds, salt, expected = encoded.split('$')
        if algorithm != 'pbkdf2_sha256' or int(rounds) != ITERATIONS:
            return False
        actual = password_hash(password, salt).split('$')[-1]
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


async def hash_work(function, *args):
    async with _HASH_SLOTS:
        return await asyncio.to_thread(function, *args)


def ensure_governance(
    conn,
    account_id: str,
    *,
    registration_method: str = 'email',
    role: str | None = None,
    is_active: int | None = None,
    must_change_password: int | None = None,
    last_active_at: float | None = None,
) -> None:
    now = time.time()
    existing = conn.execute('SELECT * FROM account_governance WHERE account_id=?', (account_id,)).fetchone()
    if not existing:
        conn.execute(
            """
            INSERT INTO account_governance (
                account_id, role, is_active, must_change_password, registration_method, last_active_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                account_id,
                role or 'user',
                1 if is_active is None else int(is_active),
                0 if must_change_password is None else int(must_change_password),
                registration_method,
                float(last_active_at if last_active_at is not None else now),
                now,
            ),
        )
        return
    updates = {'updated_at': now}
    if role is not None:
        updates['role'] = role
    if is_active is not None:
        updates['is_active'] = int(is_active)
    if must_change_password is not None:
        updates['must_change_password'] = int(must_change_password)
    if last_active_at is not None:
        updates['last_active_at'] = float(last_active_at)
    if registration_method and existing['registration_method'] == 'email' and registration_method != 'email':
        updates['registration_method'] = registration_method
    assignments = ', '.join(f'{col}=?' for col in updates)
    conn.execute(f'UPDATE account_governance SET {assignments} WHERE account_id=?', (*updates.values(), account_id))


def fetch_account(conn, *, account_id: str | None = None, email: str | None = None):
    where = 'a.account_id=?' if account_id is not None else 'a.email=?'
    param = account_id if account_id is not None else email
    return conn.execute(
        f"""
        SELECT a.*,
               COALESCE(g.role, 'user') AS role,
               COALESCE(g.is_active, 1) AS is_active,
               COALESCE(g.must_change_password, 0) AS must_change_password,
               COALESCE(g.registration_method, 'email') AS registration_method,
               COALESCE(g.last_active_at, a.created_at) AS last_active_at
        FROM accounts a
        LEFT JOIN account_governance g ON g.account_id = a.account_id
        WHERE {where}
        """,
        (param,),
    ).fetchone()


def throttle_in_transaction(conn, bucket: str, limit: int, window: int) -> None:
    """Use the caller's transaction when an OAuth signup is identified atomically."""
    now = time.time()
    conn.execute('DELETE FROM auth_throttle WHERE started_at<?', (now - 86400,))
    row = conn.execute('SELECT * FROM auth_throttle WHERE bucket=?', (bucket,)).fetchone()
    if row and now - row['started_at'] < window:
        if row['attempts'] >= limit:
            raise HTTPException(429, 'Too many attempts. Please try again later.', headers={'Retry-After': str(max(1, int(window - now + row['started_at'])))})
        conn.execute('UPDATE auth_throttle SET attempts=attempts+1 WHERE bucket=?', (bucket,))
    else:
        conn.execute('INSERT OR REPLACE INTO auth_throttle (bucket, attempts, started_at) VALUES (?, 1, ?)', (bucket, now))


def throttle(bucket: str, limit: int, window: int) -> None:
    """Persistent bounds, with the ASGI peer supplied by a trusted proxy only."""
    with transaction() as conn:
        throttle_in_transaction(conn, bucket, limit, window)


def peer(request: Request) -> str:
    settings = get_settings()
    host = request.client.host if request.client else None
    return resolve_client_ip(host, request.headers, settings.trusted_proxies)


def bearer(request: Request) -> str:
    scheme, _, value = request.headers.get('authorization', '').partition(' ')
    return value.strip() if scheme.lower() == 'bearer' else ''


def deliver_code(email: str, code: str) -> None:
    from backend.app.transactional_email import deliver_email
    deliver_email('verification', email, code=code)


def queue_notification(conn, kind, account):
    conn.execute('INSERT INTO email_outbox(kind,email,name) VALUES (?,?,?)',
                 (kind, account['email'], account['full_name']))


def flush_email_outbox():
    """Lease messages across workers; retry transient SMTP failures without losing notices."""
    from backend.app.transactional_email import deliver_email
    for _ in range(10):
        now = time.time()
        with transaction() as conn:
            row = conn.execute('SELECT * FROM email_outbox WHERE next_attempt_at<=? AND locked_until<? ORDER BY id LIMIT 1', (now, now)).fetchone()
            if not row:
                return
            conn.execute('UPDATE email_outbox SET locked_until=? WHERE id=?', (now + 60, row['id']))
        try:
            namespace = digest(get_settings().db_path + ':' + get_settings().auth_public_base_url)[:24]
            deliver_email(row['kind'], row['email'], name=row['name'],
                          idempotency_key=f'outbox/{namespace}/{row["id"]}')
        except HTTPException as exc:
            logger.warning('Queued transactional email delivery failed (kind=%s, attempt=%s, status=%s).', row['kind'], row['attempts'] + 1, exc.status_code)
            with transaction() as conn:
                conn.execute('UPDATE email_outbox SET attempts=attempts+1,next_attempt_at=?,locked_until=0 WHERE id=?',
                             (now + min(3600, 30 * 2 ** min(row['attempts'], 7)), row['id']))
        else:
            with transaction() as conn:
                conn.execute('DELETE FROM email_outbox WHERE id=?', (row['id'],))


def issue_session(conn, account_id):
    token = secrets.token_urlsafe(48)
    now = time.time()
    conn.execute('DELETE FROM sessions WHERE token_hash IN (SELECT token_hash FROM account_sessions WHERE expires_at<=?)', (now,))
    conn.execute('DELETE FROM account_sessions WHERE expires_at<=?', (now,))
    conn.execute('INSERT INTO account_sessions(token_hash,account_id,expires_at,authenticated_at) VALUES (?,?,?,?)',
                 (digest(token), account_id, now + get_settings().auth_session_seconds, now))
    conn.execute('INSERT INTO sessions (token_hash, owner_id) VALUES (?, ?)', (digest(token), account_id))
    return token


def revoke_sessions(conn, account_id):
    conn.execute('DELETE FROM sessions WHERE owner_id=?', (account_id,))
    conn.execute('DELETE FROM account_sessions WHERE account_id=?', (account_id,))
    # Revocation also cancels in-flight linking, recovery and verification capabilities.
    conn.execute('DELETE FROM oauth_states WHERE owner_id=?', (account_id,))
    conn.execute('DELETE FROM password_resets WHERE account_id=?', (account_id,))
    conn.execute('DELETE FROM email_verifications WHERE account_id=?', (account_id,))


def require_recent(conn, request, owner):
    row = conn.execute('SELECT * FROM account_sessions WHERE token_hash=? AND account_id=? AND expires_at>?',
                       (digest(bearer(request)), owner, time.time())).fetchone()
    if not row or row['authenticated_at'] < time.time() - RECENT_AUTH_SECONDS:
        raise HTTPException(403, 'Confirm your password or sign in again before changing account security.')
    return row


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    full_name: str = Field(min_length=2, max_length=100)
    phone: str = Field(default='', max_length=30)
    personal_info: str = Field(default='', max_length=2000)
    research_interests: str = Field(min_length=2, max_length=500)

    @field_validator('full_name', 'phone', 'personal_info', 'research_interests', mode='before')
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator('phone')
    @classmethod
    def phone_number(cls, value):
        if value and (not re.fullmatch(r'[+\d() .-]+', value) or not 7 <= len(re.sub(r'\D', '', value)) <= 15):
            raise ValueError('Enter a valid phone number, including country code.')
        return value


def fetch_account_for_login(conn, email: str):
    """Resolve an email address to its primary account, or uniquely linked verified OAuth identity email."""
    direct = fetch_account(conn, email=email)
    if direct:
        return direct
    matches = conn.execute(
        """
        SELECT DISTINCT a.account_id
        FROM identities i
        JOIN accounts a ON a.account_id = i.owner_id
        WHERE LOWER(i.email) = ? AND i.verified = 1 AND a.verified = 1
        """,
        (email.strip().lower(),),
    ).fetchall()
    if len(matches) == 1:
        return fetch_account(conn, account_id=matches[0]['account_id'])
    return None


class RenameInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    full_name: str = Field(min_length=2, max_length=100)

    @field_validator('full_name', mode='before')
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class EmailInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str = Field(min_length=3, max_length=254)
    turnstile_token: str = Field(default='', max_length=2048)

    @field_validator('email')
    @classmethod
    def email_address(cls, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}", value):
            raise ValueError('Enter a valid email address.')
        return value


class RegisterInput(ProfileInput, EmailInput):
    password: str = Field(min_length=12, max_length=128)
    research_interests: str = Field(default='', min_length=2, max_length=500)


class LoginInput(EmailInput):
    password: str = Field(min_length=1, max_length=128)


class ChallengeInput(BaseModel):
    registration_id: str = Field(min_length=40, max_length=100)
    turnstile_token: str = Field(default='', max_length=2048)


class VerifyInput(ChallengeInput):
    code: str = Field(pattern=r'^[0-9]{6,8}$')


class ResetInput(BaseModel):
    token: str = Field(min_length=40, max_length=128)
    password: str = Field(min_length=12, max_length=128)


class ChangeInput(BaseModel):
    current_password: str = Field(default='', max_length=128)
    password: str = Field(min_length=12, max_length=128)


class ReauthInput(BaseModel):
    password: str = Field(min_length=1, max_length=128)


def user(row):
    conn = get_connection()
    identities = conn.execute(
        'SELECT provider, display_name, email, verified FROM identities WHERE owner_id=? ORDER BY provider, rowid',
        (row['account_id'],),
    ).fetchall()
    keys = row.keys()
    if 'role' in keys and 'is_active' in keys and 'must_change_password' in keys:
        gov = row
    else:
        gov = conn.execute('SELECT * FROM account_governance WHERE account_id=?', (row['account_id'],)).fetchone()
    role = gov['role'] if gov and 'role' in gov.keys() else 'user'
    is_active = bool(gov['is_active']) if gov and 'is_active' in gov.keys() else True
    must_change = bool(gov['must_change_password']) if gov and 'must_change_password' in gov.keys() else False
    reg_method = gov['registration_method'] if gov and 'registration_method' in gov.keys() else 'email'
    raw_name_changed_at = float(row['name_changed_at']) if 'name_changed_at' in keys and row['name_changed_at'] else None
    now = time.time()
    next_name_change_at = (
        raw_name_changed_at + NAME_CHANGE_COOLDOWN_SECONDS
        if raw_name_changed_at and (now - raw_name_changed_at) < NAME_CHANGE_COOLDOWN_SECONDS
        else None
    )
    providers = list(dict.fromkeys(r['provider'] for r in identities))
    connected_accounts = [
        {
            'provider': r['provider'],
            'display_name': r['display_name'],
            'email': r['email'] if 'email' in r.keys() else '',
            'verified': bool(r['verified']),
        }
        for r in identities
    ]
    return {key: row[key] for key in ('email', 'full_name', 'phone', 'personal_info', 'research_interests')} | {
        'id': row['account_id'],
        'onboarding_required': not bool(row['full_name'].strip() and row['research_interests'].strip()),
        'has_password': bool(row['password_hash']),
        'providers': providers,
        'connected_accounts': connected_accounts,
        'name_changed_at': raw_name_changed_at,
        'next_name_change_at': next_name_change_at,
        'role': role,
        'is_active': is_active,
        'must_change_password': must_change,
        'registration_method': reg_method,
    }


def _generate_otp() -> str:
    length = get_settings().otp_length
    return f'{secrets.randbelow(10 ** length):0{length}d}'


def challenge_response(registration_id: str, email: str):
    settings = get_settings()
    cooldown = settings.otp_resend_cooldown_seconds
    return dict(
        registration_id=registration_id,
        email=email,
        resend_after=cooldown,
        expires_in=settings.otp_expiration_minutes * 60,
        otp_length=settings.otp_length,
        message='If this address is eligible, a verification code has been sent. Check your inbox and spam folder.',
    )


def create_challenge(conn, account_id, email, context=None):
    registration_id, code = secrets.token_urlsafe(32), _generate_otp()
    now = time.time()
    # Share delivery cooldown across registration, password login and recovery.
    conn.execute('INSERT OR REPLACE INTO auth_throttle(bucket,attempts,started_at) VALUES (?,1,?)',
                 ('resend-email-cooldown:' + digest(email), now))
    otp_ttl = get_settings().otp_expiration_minutes * 60
    conn.execute('DELETE FROM email_verifications WHERE account_id=? OR expires_at<?', (account_id, now))
    conn.execute('INSERT INTO email_verifications(challenge_hash,account_id,code_hash,expires_at,sent_at,context_json,email) VALUES (?,?,?,?,?,?,?)',
                 (digest(registration_id), account_id, digest(registration_id + ':' + code), now + otp_ttl, now, json.dumps(context or {}), email))
    return registration_id, code


async def send_challenge(registration_id, email, code):
    try:
        await asyncio.to_thread(deliver_code, email, code)
    except HTTPException:
        with transaction() as conn:
            conn.execute('DELETE FROM email_verifications WHERE challenge_hash=?', (digest(registration_id),))
        raise


@router.get('/turnstile')
async def turnstile_config():
    """Return public Cloudflare Turnstile configuration without exposing secrets."""
    return turnstile_public_config()


@router.post('/register')
async def register(value: RegisterInput, request: Request):
    from backend.app.entitlements import settings as entitlement_settings, prepare_signup
    config = entitlement_settings()
    throttle('register-ip:' + peer(request), config['signup_ip_limit'], config['signup_window_seconds'])
    throttle('register-email:' + digest(value.email), 5, 3600)
    await verify_turnstile(value.turnstile_token, action='register', request=request)
    encoded = await hash_work(password_hash, value.password)
    with transaction() as conn:
        existing = conn.execute('SELECT * FROM accounts WHERE email=?', (value.email,)).fetchone()
        # Never overwrite an already-verified account.
        if existing and existing['verified']:
            # Match the observable cooldown of a newly registered address.
            conn.execute('INSERT OR REPLACE INTO auth_throttle(bucket,attempts,started_at) VALUES (?,1,?)',
                         ('resend-email-cooldown:' + digest(value.email), time.time()))
            return challenge_response(secrets.token_urlsafe(32), value.email)
        # If an unverified OAuth attempt existed for this email, clear its unverified identity so email registration can proceed cleanly.
        if existing and not existing['password_hash']:
            conn.execute('DELETE FROM identities WHERE owner_id=?', (existing['account_id'],))
        account_id = existing['account_id'] if existing else 'acct_' + secrets.token_hex(16)
        now = time.time()
        conn.execute(
            '''
            INSERT INTO accounts (
                account_id, email, password_hash, full_name, phone, personal_info, research_interests, verified, created_at
            ) VALUES (?,?,?,?,?,?,?,0,?)
            ON CONFLICT(email) DO UPDATE SET
                password_hash=excluded.password_hash,
                full_name=excluded.full_name,
                phone=excluded.phone,
                personal_info=excluded.personal_info,
                research_interests=excluded.research_interests
            ''',
            (account_id, value.email, encoded, value.full_name, value.phone, value.personal_info, value.research_interests, now),
        )
        ensure_governance(conn, account_id, registration_method='email', last_active_at=now)
        prepare_signup(conn, account_id, value.email)
        registration_id, code = create_challenge(conn, account_id, value.email)
    await send_challenge(registration_id, value.email, code)
    return challenge_response(registration_id, value.email)


@router.post('/verify')
def verify(value: VerifyInput, request: Request, tasks: BackgroundTasks):
    throttle('verify-ip:' + peer(request), 30, 900)
    failure, token = None, None
    with transaction() as conn:
        row = conn.execute('SELECT * FROM email_verifications WHERE challenge_hash=?', (digest(value.registration_id),)).fetchone()
        if not row or row['expires_at'] <= time.time() or row['attempts'] >= get_settings().otp_max_attempts:
            failure = 'This verification code expired or was already used. Request a new code.'
        elif not hmac.compare_digest(row['code_hash'], digest(value.registration_id + ':' + value.code)):
            conn.execute('UPDATE email_verifications SET attempts=attempts+1 WHERE challenge_hash=?', (row['challenge_hash'],))
            failure = 'The verification code is incorrect. Please check it and try again.'
        else:
            context = json.loads(row['context_json'])
            account = fetch_account(conn, account_id=row['account_id'])
            if not account:
                raise HTTPException(400, 'This verification request is no longer valid. Please register again.')
            if context.get('intent') == 'link':
                session = conn.execute('SELECT 1 FROM account_sessions WHERE token_hash=? AND account_id=? AND expires_at>?',
                                       (context['session_hash'], row['account_id'], time.time())).fetchone()
                if not session:
                    raise HTTPException(400, 'The linking session expired. Sign in again.')
                linked = conn.execute('SELECT owner_id FROM identities WHERE provider=? AND subject=?',
                                      (context['provider'], context['subject'])).fetchone()
                if linked and linked['owner_id'] != row['account_id']:
                    raise HTTPException(409, 'This provider is already linked to another Semagist account.')
                if not linked:
                    conn.execute('INSERT INTO identities(provider,subject,owner_id,display_name,email) VALUES (?,?,?,?,?)',
                                 (context['provider'], context['subject'], row['account_id'], context['name'], context.get('email', '')))
            else:
                conn.execute('UPDATE accounts SET verified=1 WHERE account_id=?', (row['account_id'],))
                ensure_governance(conn, row['account_id'], registration_method=context.get('provider', 'email'), last_active_at=time.time())
                if not account['verified']:
                    queue_notification(conn, 'welcome', account)
            from backend.app.entitlements import claim_welcome
            if context.get('provider'):
                conn.execute('UPDATE identities SET verified=1 WHERE owner_id=? AND provider=?', (row['account_id'], context['provider']))
            claim_welcome(conn, row['account_id'])
            conn.execute('DELETE FROM email_verifications WHERE account_id=?', (row['account_id'],))
            conn.execute('INSERT INTO profiles(owner_id,name,research_area) VALUES (?,?,?) ON CONFLICT(owner_id) DO UPDATE SET name=excluded.name,research_area=excluded.research_area',
                         (row['account_id'], account['full_name'], account['research_interests']))
            if context.get('oauth'):
                if context.get('session_hash'):
                    conn.execute('DELETE FROM account_sessions WHERE token_hash=?', (context['session_hash'],))
                    conn.execute('DELETE FROM sessions WHERE token_hash=?', (context['session_hash'],))
                token = issue_session(conn, row['account_id'])
            account = fetch_account(conn, account_id=row['account_id'])
    if failure:
        raise HTTPException(400, failure)
    tasks.add_task(flush_email_outbox)
    result = dict(verified=True, message='Email verified. You can now sign in.')
    if token:
        result.update(token=token, user=user(account))
    return result


@router.post('/resend')
async def resend(value: ChallengeInput, request: Request):
    throttle('resend-ip:' + peer(request), 12, 3600)
    await verify_turnstile(value.turnstile_token, action='resend_otp', request=request)
    settings = get_settings()
    cooldown = settings.otp_resend_cooldown_seconds
    otp_ttl = settings.otp_expiration_minutes * 60
    now, code = time.time(), _generate_otp()
    with transaction() as conn:
        row = conn.execute('SELECT v.*,a.email AS account_email FROM email_verifications v JOIN accounts a ON a.account_id=v.account_id WHERE v.challenge_hash=?', (digest(value.registration_id),)).fetchone()
        if not row or row['sends'] >= 5 or row['expires_at'] + 3600 < now:
            raise HTTPException(400, 'Start verification again to request a new code.')
        if now - row['sent_at'] < cooldown:
            raise HTTPException(429, 'Please wait a minute before requesting another code.', headers={'Retry-After': str(max(1, int(cooldown - now + row['sent_at'])))})
        conn.execute('UPDATE email_verifications SET code_hash=?,expires_at=?,sent_at=?,sends=sends+1,attempts=0 WHERE challenge_hash=?',
            (digest(value.registration_id + ':' + code), now + otp_ttl, now, digest(value.registration_id)))
        conn.execute('INSERT OR REPLACE INTO auth_throttle(bucket,attempts,started_at) VALUES (?,1,?)',
                     ('resend-email-cooldown:' + digest(row['email'] or row['account_email']), now))
    try:
        await asyncio.to_thread(deliver_code, row['email'] or row['account_email'], code)
    except HTTPException:
        with transaction() as conn:
            conn.execute('UPDATE email_verifications SET code_hash=?,expires_at=?,sent_at=?,sends=sends-1,attempts=? WHERE challenge_hash=? AND code_hash=?',
                         (row['code_hash'], row['expires_at'], row['sent_at'], row['attempts'], digest(value.registration_id), digest(value.registration_id + ':' + code)))
        raise
    return challenge_response(value.registration_id, row['email'] or row['account_email'])


@router.post('/resend-by-email')
async def resend_by_email(value: EmailInput, request: Request):
    """Non-enumerating resend endpoint when a user opens the verification modal in a new tab."""
    cooldown = get_settings().otp_resend_cooldown_seconds
    throttle('resend-email-ip:' + peer(request), 10, 3600)
    throttle('resend-email:' + digest(value.email), 5, 3600)
    throttle('resend-email-cooldown:' + digest(value.email), 1, cooldown)
    await verify_turnstile(value.turnstile_token, action='resend_otp', request=request)
    registration_id = secrets.token_urlsafe(32)
    code = None
    with transaction() as conn:
        existing = conn.execute('SELECT * FROM accounts WHERE email=? AND verified=0', (value.email,)).fetchone()
        if existing:
            prior = conn.execute('SELECT * FROM email_verifications WHERE account_id=?', (existing['account_id'],)).fetchone()
            if prior and time.time() - prior['sent_at'] < cooldown:
                raise HTTPException(429, 'Please wait before requesting another verification code.',
                                    headers={'Retry-After': str(max(1, math.ceil(cooldown - time.time() + prior['sent_at'])))})
            registration_id, code = create_challenge(conn, existing['account_id'], value.email)
    if code is not None:
        await send_challenge(registration_id, value.email, code)
    return challenge_response(registration_id, value.email)


@router.post('/login')
async def login(value: LoginInput, request: Request):
    throttle('login-ip:' + peer(request), 30, 900)
    throttle('login-email:' + digest(value.email), 10, 900)
    await verify_turnstile(value.turnstile_token, action='login', request=request)
    row = fetch_account_for_login(get_connection(), value.email)
    encoded = row['password_hash'] if row and row['password_hash'] else DUMMY_HASH
    valid = await hash_work(password_matches, value.password, encoded)
    challenge = None
    with transaction() as conn:
        current = fetch_account_for_login(conn, value.email)
        if not current or not valid or not current['password_hash'] or current['password_hash'] != encoded:
            raise HTTPException(401, 'Email or password is incorrect. Check your details, reset your password, or create an account if you have not registered.')
        if not current['is_active']:
            raise HTTPException(403, 'This account has been suspended. Contact an administrator.')
        if not current['verified']:
            prior = conn.execute('SELECT * FROM email_verifications WHERE account_id=?', (current['account_id'],)).fetchone()
            cooldown = get_settings().otp_resend_cooldown_seconds
            remaining = max(0, math.ceil(cooldown - time.time() + prior['sent_at'])) if prior else 0
            if remaining:
                # The challenge identifier is stored only as a hash. The browser
                # can retain its own pending identifier; never fabricate a new one.
                return dict(verification_required=True, registration_id='', email=current['email'],
                            resend_after=remaining, otp_length=get_settings().otp_length,
                            message='Verify your email before signing in. Use your latest code or request a new one after the countdown.')
            throttle_in_transaction(conn, 'login-otp-email:' + digest(current['email']), 5, 3600)
            registration_id, code = create_challenge(conn, current['account_id'], current['email'])
            challenge = (registration_id, current['email'], code)
        else:
            token = issue_session(conn, current['account_id'])
            ensure_governance(conn, current['account_id'], last_active_at=time.time())
            conn.execute('DELETE FROM auth_throttle WHERE bucket=?', ('login-email:' + digest(value.email),))
            current = fetch_account(conn, account_id=current['account_id'])
    if challenge:
        await send_challenge(*challenge)
        return dict(verification_required=True, **challenge_response(challenge[0], challenge[1]))
    return dict(token=token, user=user(current))


@router.post('/forgot-password')
async def forgot_password(value: EmailInput, request: Request):
    throttle('forgot-ip:' + peer(request), 12, 3600)
    throttle('forgot-email:' + digest(value.email), 3, 3600)
    await verify_turnstile(value.turnstile_token, action='forgot_password', request=request)
    token = secrets.token_urlsafe(48)
    with transaction() as conn:
        row = fetch_account_for_login(conn, value.email)
        if not row:
            raise HTTPException(404, detail=dict(code='account_not_found',
                message='No account is registered with this email. Create an account to continue.'))
        if not row['is_active']:
            raise HTTPException(403, detail=dict(code='account_suspended',
                message='This account has been suspended. Contact an administrator for help.'))
        if not row['verified']:
            raise HTTPException(403, detail=dict(code='verification_required',
                message='Verify your email before resetting your password.'))
        conn.execute('DELETE FROM password_resets WHERE account_id=? OR expires_at<=?', (row['account_id'], time.time()))
        conn.execute('INSERT INTO password_resets (token_hash, account_id, expires_at) VALUES (?,?,?)',
                     (digest(token), row['account_id'], time.time() + RESET_SECONDS))
    # Explicit recovery feedback is the product policy; only confirm accepted delivery.
    await asyncio.to_thread(deliver_reset, row['email'], row['full_name'], token)
    return dict(message='We sent a password reset link. Check your inbox to continue.')


def deliver_reset(email, name, token):
    from backend.app.transactional_email import deliver_email
    try:
        deliver_email('password_reset', email, name=name, token=token)
    except Exception as exc:
        logger.warning('Password reset email failed (error_type=%s); revoking unused reset token.', type(exc).__name__)
        with transaction() as conn:
            conn.execute('DELETE FROM password_resets WHERE token_hash=?', (digest(token),))
        raise HTTPException(503, detail=dict(code='reset_delivery_failed',
            message='We could not send your password reset email. Please try again shortly.')) from exc


@router.post('/reset-password')
async def reset_password(value: ResetInput, request: Request, tasks: BackgroundTasks):
    throttle('reset-ip:' + peer(request), 20, 900)
    # Peek account role to decide hash algorithm (Argon2id for admins or argon2 hashes; PBKDF2-600k or Argon2id).
    encoded = await hash_work(argon2id_hash, value.password)
    with transaction() as conn:
        row = conn.execute('SELECT * FROM password_resets WHERE token_hash=? AND expires_at>?', (digest(value.token), time.time())).fetchone()
        if not row:
            raise HTTPException(400, 'This reset link expired or was already used. Request a new one.')
        account = fetch_account(conn, account_id=row['account_id'])
        if not account or not account['verified'] or not account['is_active']:
            raise HTTPException(400, 'This reset link is no longer valid.')
        conn.execute('UPDATE accounts SET password_hash=? WHERE account_id=?', (encoded, account['account_id']))
        ensure_governance(conn, account['account_id'], must_change_password=0)
        revoke_sessions(conn, account['account_id'])
        queue_notification(conn, 'password_changed', account)
    tasks.add_task(flush_email_outbox)
    return dict(ok=True, message='Password reset. Sign in with your new password.')


@router.post('/reauthenticate')
async def reauthenticate(value: ReauthInput, request: Request, owner: str = Depends(get_current_user)):
    throttle('reauth-account:' + owner, 8, 900)
    account = fetch_account(get_connection(), account_id=owner)
    if not account or not account['verified'] or not account['is_active'] or not await hash_work(password_matches, value.password, account['password_hash'] or DUMMY_HASH):
        raise HTTPException(401, 'Your current password is incorrect.')
    with transaction() as conn:
        current = conn.execute('SELECT password_hash FROM accounts WHERE account_id=?', (owner,)).fetchone()
        if not current or current['password_hash'] != account['password_hash']:
            raise HTTPException(401, 'Your account security changed. Sign in again.')
        changed = conn.execute('UPDATE account_sessions SET authenticated_at=? WHERE token_hash=? AND account_id=? AND expires_at>?',
                               (time.time(), digest(bearer(request)), owner, time.time()))
        if not changed.rowcount:
            raise HTTPException(401, 'Sign in again to continue.')
    return dict(ok=True)


@router.post('/change-password')
async def change_password(value: ChangeInput, request: Request, tasks: BackgroundTasks, owner: str = Depends(get_current_user_allow_password_change)):
    throttle('change-account:' + owner, 8, 900)
    account = fetch_account(get_connection(), account_id=owner)
    if not account or not account['verified'] or not account['is_active']:
        raise HTTPException(401, 'Sign in to continue.')
    if account['password_hash'] and not await hash_work(password_matches, value.current_password, account['password_hash']):
        raise HTTPException(401, 'Your current password is incorrect.')
    hash_fn = argon2id_hash if (account['role'] in ('admin', 'super_admin') or (account['password_hash'] or '').startswith('$argon2')) else password_hash
    encoded = await hash_work(hash_fn, value.password)
    with transaction() as conn:
        current = conn.execute('SELECT password_hash FROM accounts WHERE account_id=?', (owner,)).fetchone()
        active = conn.execute('SELECT 1 FROM account_sessions WHERE token_hash=? AND account_id=? AND expires_at>?',
                              (digest(bearer(request)), owner, time.time())).fetchone()
        if not active or not current or current['password_hash'] != account['password_hash']:
            raise HTTPException(401, 'Sign in again before changing your password.')
        if not account['password_hash']:
            require_recent(conn, request, owner)
        conn.execute('UPDATE accounts SET password_hash=? WHERE account_id=?', (encoded, owner))
        ensure_governance(conn, owner, must_change_password=0, last_active_at=time.time())
        revoke_sessions(conn, owner)
        token = issue_session(conn, owner)
        queue_notification(conn, 'password_changed', account)
        updated = fetch_account(conn, account_id=owner)
    tasks.add_task(flush_email_outbox)
    return dict(token=token, user=user(updated))


@router.get('/me')
def me(owner: str = Depends(get_current_user_allow_password_change)):
    row = fetch_account(get_connection(), account_id=owner)
    if not row or not row['verified']:
        raise HTTPException(401, 'Sign in with a verified account to continue.')
    if not row['is_active']:
        raise HTTPException(403, 'This account has been suspended. Contact an administrator.')
    return user(row)


def _enforce_monthly_rename(row, now: float) -> None:
    last_changed = row['name_changed_at'] if 'name_changed_at' in row.keys() and row['name_changed_at'] else None
    if last_changed and (now - float(last_changed)) < NAME_CHANGE_COOLDOWN_SECONDS:
        next_date = datetime.fromtimestamp(float(last_changed) + NAME_CHANGE_COOLDOWN_SECONDS, tz=timezone.utc).strftime('%Y-%m-%d')
        raise HTTPException(
            429,
            f'Display name can only be changed once every 30 days. Next change available on {next_date}.',
        )


@router.post('/rename')
def rename_me(value: RenameInput, owner: str = Depends(get_current_user)):
    now = time.time()
    with transaction() as conn:
        current = fetch_account(conn, account_id=owner)
        if not current or not current['verified']:
            raise HTTPException(401, 'Sign in with a verified account to continue.')
        if value.full_name == current['full_name']:
            return me(owner)
        _enforce_monthly_rename(current, now)
        conn.execute(
            'UPDATE accounts SET full_name=?, name_changed_at=? WHERE account_id=? AND verified=1',
            (value.full_name, now, owner),
        )
        conn.execute(
            'INSERT INTO profiles(owner_id,name,research_area) VALUES (?,?,?) ON CONFLICT(owner_id) DO UPDATE SET name=excluded.name',
            (owner, value.full_name, current['research_interests']),
        )
    return me(owner)


@router.put('/me')
def update_me(value: ProfileInput, owner: str = Depends(get_current_user)):
    now = time.time()
    with transaction() as conn:
        current = fetch_account(conn, account_id=owner)
        if not current or not current['verified']:
            raise HTTPException(401, 'Sign in with a verified account to continue.')
        was_onboarded = bool(current['full_name'].strip() and current['research_interests'].strip())
        name_changed = value.full_name != current['full_name']
        if name_changed and was_onboarded:
            _enforce_monthly_rename(current, now)
            conn.execute(
                'UPDATE accounts SET full_name=?,name_changed_at=?,phone=?,personal_info=?,research_interests=? WHERE account_id=? AND verified=1',
                (value.full_name, now, value.phone, value.personal_info, value.research_interests, owner),
            )
        else:
            conn.execute(
                'UPDATE accounts SET full_name=?,phone=?,personal_info=?,research_interests=? WHERE account_id=? AND verified=1',
                (value.full_name, value.phone, value.personal_info, value.research_interests, owner),
            )
        conn.execute('INSERT INTO profiles(owner_id,name,research_area) VALUES (?,?,?) ON CONFLICT(owner_id) DO UPDATE SET name=excluded.name,research_area=excluded.research_area',
                     (owner, value.full_name, value.research_interests))
    return me(owner)


@router.post('/signout')
def signout(request: Request, owner: str = Depends(get_current_user_allow_password_change)):
    token_hash = digest(bearer(request))
    with transaction() as conn:
        conn.execute('DELETE FROM oauth_states WHERE session_hash=?', (token_hash,))
        conn.execute('DELETE FROM account_sessions WHERE token_hash=? AND account_id=?', (token_hash, owner))
        conn.execute('DELETE FROM sessions WHERE token_hash=?', (token_hash,))
    return dict(ok=True)
