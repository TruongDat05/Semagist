"""Auth migrations retain existing users; security email notices survive SMTP failures."""
import sqlite3
import time

from fastapi import HTTPException

from backend.app.core.db import get_connection, transaction
from backend.app.routes import accounts
from backend.app import transactional_email


def test_auth_upgrade_preserves_existing_account_identity_session_and_pending_code(tmp_path):
    path = str(tmp_path / 'previous-version.db')
    with sqlite3.connect(path) as conn:
        conn.executescript('''
            CREATE TABLE accounts (
                account_id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                full_name TEXT NOT NULL, phone TEXT NOT NULL, personal_info TEXT NOT NULL DEFAULT '',
                research_interests TEXT NOT NULL, verified INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
            );
            CREATE TABLE account_sessions (token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL, expires_at REAL NOT NULL);
            CREATE TABLE email_verifications (challenge_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL,
                code_hash TEXT NOT NULL,expires_at REAL NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,
                sent_at REAL NOT NULL,sends INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE identities(provider TEXT NOT NULL,subject TEXT NOT NULL,owner_id TEXT NOT NULL,
                display_name TEXT NOT NULL,PRIMARY KEY(provider,subject));
        ''')
        conn.execute('INSERT INTO accounts(account_id,email,password_hash,full_name,phone,personal_info,research_interests,verified,created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                     ('existing', 'researcher@example.org', 'retained-password-hash', 'Researcher', '', '', 'Retrieval', 1, 123.0))
        conn.execute('INSERT INTO account_sessions VALUES (?,?,?)', ('session-hash', 'existing', time.time() + 600))
        conn.execute('INSERT INTO email_verifications VALUES (?,?,?,?,?,?,?)', ('challenge-hash', 'existing', 'code-hash', time.time() + 600, 2, time.time(), 3))
        conn.execute('INSERT INTO identities(provider,subject,owner_id,display_name) VALUES (?,?,?,?)', ('github', 'stable-subject', 'existing', 'Researcher'))
    conn = get_connection(path)
    assert conn.execute('SELECT password_hash FROM accounts').fetchone()[0] == 'retained-password-hash'
    session = conn.execute('SELECT * FROM account_sessions').fetchone()
    assert session['token_hash'] == 'session-hash' and session['authenticated_at'] == 0
    challenge = conn.execute('SELECT * FROM email_verifications').fetchone()
    assert (challenge['code_hash'], challenge['attempts'], challenge['sends']) == ('code-hash', 2, 3)
    assert challenge['context_json'] == '{}'
    assert conn.execute('SELECT owner_id FROM identities').fetchone()[0] == 'existing'


def test_security_notice_retries_after_failure_and_recovers_an_expired_worker_lease(monkeypatch):
    with transaction() as conn:
        accounts.queue_notification(conn, 'password_changed', dict(email='researcher@example.org', full_name='Researcher'))
    attempted_keys = []
    def unavailable(*args, **kwargs):
        attempted_keys.append(kwargs['idempotency_key'])
        raise HTTPException(503, 'SMTP unavailable')
    monkeypatch.setattr(transactional_email, 'deliver_email', unavailable)
    accounts.flush_email_outbox()
    conn = get_connection()
    row = conn.execute('SELECT * FROM email_outbox').fetchone()
    assert row['attempts'] == 1 and row['next_attempt_at'] > time.time()
    accepted = []
    monkeypatch.setattr(transactional_email, 'deliver_email', lambda *args, **kwargs: accepted.append((args, kwargs)))
    accounts.flush_email_outbox()
    assert not accepted, 'A transient failure must respect its backoff'
    with transaction() as conn:
        conn.execute('UPDATE email_outbox SET next_attempt_at=0,locked_until=?', (time.time() + 600,))
    accounts.flush_email_outbox()
    assert not accepted, 'Another live worker owns this delivery'
    with transaction() as conn:
        conn.execute('UPDATE email_outbox SET locked_until=?', (time.time() - 1,))
    accounts.flush_email_outbox()
    assert len(accepted) == 1
    assert accepted[0][0] == ('password_changed', 'researcher@example.org')
    assert accepted[0][1] == {'name': 'Researcher', 'idempotency_key': attempted_keys[0]}
    assert not conn.execute('SELECT 1 FROM email_outbox').fetchone()
