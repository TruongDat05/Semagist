"""Manage SQLite database schema, connections, and transactions.

Provide SQLite initialization, connection management with WAL mode,
and atomic transaction contexts for owner-scoped data and accounting.
"""

from contextlib import contextmanager
from pathlib import Path
from typing import Generator, Optional
import sqlite3
import threading

from backend.app.core.config import get_settings

_local = threading.local()
_init_lock = threading.RLock()


def _artifact_migration(conn):
    from backend.app.core.artifact_migration import migrate_artifacts
    migrate_artifacts(conn)


def _credit_migration(conn):
    from backend.app.core.credit_schema import migrate_credit_schema
    migrate_credit_schema(conn)


def _entitlement_migration(conn):
    from backend.app.core.entitlement_schema import migrate_entitlements
    migrate_entitlements(conn)


def _reward_identity_migration(conn):
    from backend.app.core.entitlement_schema import migrate_reward_identities
    migrate_reward_identities(conn)


def _research_memory_migration(conn):
    from backend.app.core.memory_schema import migrate_research_memory
    migrate_research_memory(conn)


def _conversation_title_migration(conn):
    from backend.app.conversation_titles import migrate_conversation_titles
    migrate_conversation_titles(conn)


def _runtime_migration(conn):
    from backend.app.core.runtime import migrate_runtime
    migrate_runtime(conn)


def _retrieval_requests_migration(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS retrieval_requests (
            owner_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (owner_id, request_id)
        );
    """)


def _admin_reporting_migration(conn):
    from backend.app.telemetry.admin_schema import migrate_admin_reporting
    migrate_admin_reporting(conn)


def _reading_fact_migration(conn):
    from backend.app.telemetry.admin_schema import migrate_reading_fact_idempotency
    migrate_reading_fact_idempotency(conn)


def _payment_migration(conn):
    from backend.app.core.payment_schema import migrate_payment_schema
    migrate_payment_schema(conn)


def _turnstile_tokens_migration(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS turnstile_used_tokens (
            token_hash TEXT PRIMARY KEY,
            expires_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_turnstile_used_expires ON turnstile_used_tokens(expires_at);
    """)



def _stem_migration(conn):
    from backend.app.research_metadata.store import migrate
    migrate(conn)


def _feed_migration(conn):
    from backend.app.research_metadata.feed import migrate
    migrate(conn)


def _progress_migration(conn):
    from backend.app.research_metadata.library import migrate_progress
    migrate_progress(conn)


_MIGRATIONS = (
    ('phase1_artifacts_v1', _artifact_migration),
    ('phase2_credits_v1', _credit_migration),
    ('phase3_entitlements_v1', _entitlement_migration),
    ('phase4_runtime_v1', _runtime_migration),
    ('phase4_retrieval_requests_v1', _retrieval_requests_migration),
    ('phase5_payments_v1', _payment_migration),
    ('phase6_user_feedback_vote_v1', _runtime_migration),
    ('phase7_admin_reporting_v1', _admin_reporting_migration),
    ('phase8_reading_fact_idempotency_v1', _reading_fact_migration),
    ('phase9_reward_identities_v1', _reward_identity_migration),
    ('phase10_research_memory_v1', _research_memory_migration),
    ('phase11_conversation_titles_v1', _conversation_title_migration),
    ('phase12_turnstile_tokens_v1', _turnstile_tokens_migration),
    ('phase15_stem_v1', _stem_migration),
    ('phase16_research_feed_v1', _feed_migration),
    ('phase17_edition_progress_v1', _progress_migration),
)

_DATA_TABLES = (
    'papers',
    'accounts',
    'runs',
    'conversations',
    'annotations',
    'paper_notebooks',
    'memories',
    'reading_states',
    'usage_ledger',
)


def _needs_init(conn: sqlite3.Connection) -> bool:
    """Read-only check whether base initialization or any migration is pending."""
    try:
        applied = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
    except sqlite3.OperationalError:
        return True
    return any(name not in applied for name, _ in _MIGRATIONS)


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Return a thread-local SQLite connection with WAL mode and foreign keys enabled."""
    target_path = db_path or get_settings().db_path
    if not hasattr(_local, "connections"):
        _local.connections = {}

    if target_path not in _local.connections:
        if target_path != ":memory:":
            Path(target_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(target_path, timeout=8.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=8000;")
        if target_path == ":memory:" or str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() != "wal":
            conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        # Billing writes must survive power loss as well as a process restart.
        conn.execute("PRAGMA synchronous=FULL;" if get_settings().app.environment != 'development' else "PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA wal_autocheckpoint=1000;")
        conn.execute("PRAGMA journal_size_limit=67108864;")
        _local.connections[target_path] = conn
        if _needs_init(conn):
            with _init_lock:
                if _needs_init(conn):
                    init_db(target_path)
    return _local.connections[target_path]


@contextmanager
def transaction(db_path: Optional[str] = None) -> Generator[sqlite3.Connection, None, None]:
    """Execute a block within an atomic SQLite transaction."""
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Safely migrate passages and vectors tables to compound primary keys (paper_id, passage_id).

    Preserves all existing rows without deleting the database.
    """
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='passages'")
    if cursor.fetchone():
        cols = conn.execute("PRAGMA table_info(passages)").fetchall()
        pk_cols = {c["name"] for c in cols if c["pk"] > 0}
        has_fingerprint = any(c["name"] == "fingerprint" for c in cols)
        if pk_cols != {"paper_id", "passage_id"}:
            conn.execute("PRAGMA foreign_keys=OFF;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS passages_migrated (
                    passage_id TEXT NOT NULL,
                    parent_passage_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    section_id TEXT NOT NULL,
                    section_path TEXT NOT NULL,
                    paragraph_order INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    source_locator TEXT NOT NULL,
                    offset_start INTEGER DEFAULT 0,
                    offset_end INTEGER DEFAULT 0,
                    fingerprint TEXT,
                    PRIMARY KEY (paper_id, passage_id),
                    FOREIGN KEY (paper_id) REFERENCES papers(paper_id) ON DELETE CASCADE
                );
            """)
            if has_fingerprint:
                conn.execute("""
                    INSERT OR IGNORE INTO passages_migrated (
                        passage_id, parent_passage_id, paper_id, section_id,
                        section_path, paragraph_order, text, source_locator,
                        offset_start, offset_end, fingerprint
                    )
                    SELECT passage_id, parent_passage_id, paper_id, section_id,
                           section_path, paragraph_order, text, source_locator,
                           offset_start, offset_end, fingerprint
                    FROM passages;
                """)
            else:
                conn.execute("""
                    INSERT OR IGNORE INTO passages_migrated (
                        passage_id, parent_passage_id, paper_id, section_id,
                        section_path, paragraph_order, text, source_locator,
                        offset_start, offset_end
                    )
                    SELECT passage_id, parent_passage_id, paper_id, section_id,
                           section_path, paragraph_order, text, source_locator,
                           offset_start, offset_end
                    FROM passages;
                """)
            conn.execute("DROP TABLE passages;")
            conn.execute("ALTER TABLE passages_migrated RENAME TO passages;")
            conn.execute("PRAGMA foreign_keys=ON;")
        elif not has_fingerprint:
            conn.execute("ALTER TABLE passages ADD COLUMN fingerprint TEXT;")

    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='vectors'")
    if cursor.fetchone():
        cols = conn.execute("PRAGMA table_info(vectors)").fetchall()
        pk_cols = {c["name"] for c in cols if c["pk"] > 0}
        if pk_cols != {"paper_id", "passage_id"}:
            conn.execute("PRAGMA foreign_keys=OFF;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS vectors_migrated (
                    passage_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    embedding BLOB NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (paper_id, passage_id),
                    FOREIGN KEY (paper_id) REFERENCES papers(paper_id) ON DELETE CASCADE
                );
            """)
            conn.execute("""
                INSERT OR IGNORE INTO vectors_migrated (
                    passage_id, paper_id, owner_id, model_id, embedding, created_at
                )
                SELECT passage_id, paper_id, owner_id, model_id, embedding, created_at
                FROM vectors;
            """)
            conn.execute("DROP TABLE vectors;")
            conn.execute("ALTER TABLE vectors_migrated RENAME TO vectors;")
            conn.execute("PRAGMA foreign_keys=ON;")

    # 3. Check runs table
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='runs'")
    if cursor.fetchone():
        cols = conn.execute("PRAGMA table_info(runs)").fetchall()
        if not any(c["name"] == "retrieval_fallback_reason" for c in cols):
            conn.execute("ALTER TABLE runs ADD COLUMN retrieval_fallback_reason TEXT;")
        has_limitations = any(c["name"] == "limitations" for c in cols)
        if not has_limitations:
            conn.execute("ALTER TABLE runs ADD COLUMN limitations TEXT;")
        for name, definition in (("answering_metadata", "TEXT"), ("verification_trace", "TEXT"), ("question", "TEXT"), ("images", "TEXT"), ("chat_id", "TEXT"), ("follow_ups", "TEXT"), ("tokens_used", "INTEGER DEFAULT 0"), ("research_options", "TEXT")):
            if not any(c["name"] == name for c in cols):
                conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {definition}")


def init_db(db_path: Optional[str] = None) -> None:
    """Initialize SQLite tables for papers, passages, vectors, runs, accounts, pricing, and usage."""
    target_path = db_path or get_settings().db_path
    if target_path != ":memory:":
        Path(target_path).parent.mkdir(parents=True, exist_ok=True)

    with _init_lock:
        conn = get_connection(target_path)
        with conn:
            _migrate_schema(conn)
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, owner_id TEXT NOT NULL);

                CREATE TABLE IF NOT EXISTS papers (
                    paper_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    arxiv_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    canonical_url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    parser_version TEXT NOT NULL,
                    lexical_ready INTEGER DEFAULT 0,
                    semantic_ready INTEGER DEFAULT 0,
                    indexing_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (owner_id, arxiv_id, version, content_hash)
                );

                CREATE TABLE IF NOT EXISTS sections (
                    section_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    heading TEXT NOT NULL,
                    path TEXT NOT NULL,
                    section_order INTEGER NOT NULL,
                    section_type TEXT,
                    PRIMARY KEY (paper_id, section_id),
                    FOREIGN KEY (paper_id) REFERENCES papers(paper_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS passages (
                    passage_id TEXT NOT NULL,
                    parent_passage_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    section_id TEXT NOT NULL,
                    section_path TEXT NOT NULL,
                    paragraph_order INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    source_locator TEXT NOT NULL,
                    offset_start INTEGER DEFAULT 0,
                    offset_end INTEGER DEFAULT 0,
                    fingerprint TEXT,
                    PRIMARY KEY (paper_id, passage_id),
                    FOREIGN KEY (paper_id) REFERENCES papers(paper_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS vectors (
                    passage_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    embedding BLOB NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (paper_id, passage_id),
                    FOREIGN KEY (paper_id) REFERENCES papers(paper_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    request_fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL,
                    retrieval_mode TEXT,
                    retrieval_fallback_reason TEXT,
                    serving_model TEXT,
                    fallback_reason TEXT,
                    answer_blocks TEXT,
                    evidence_ids TEXT,
                    step_progress TEXT,
                    error_message TEXT,
                    limitations TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deadline TEXT NOT NULL,
                    chat_id TEXT,
                    question TEXT,
                    images TEXT,
                    follow_ups TEXT,
                    answering_metadata TEXT,
                    verification_trace TEXT,
                    tokens_used INTEGER DEFAULT 0,
                    research_options TEXT,
                    UNIQUE (owner_id, request_id)
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    chat_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    usage_estimated INTEGER NOT NULL DEFAULT 0,
                    exhausted INTEGER NOT NULL DEFAULT 0,
                    token_limit INTEGER NOT NULL DEFAULT 500000,
                    FOREIGN KEY (paper_id) REFERENCES papers(paper_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS quotas (
                    owner_id TEXT NOT NULL,
                    date TEXT NOT NULL,
                    new_indexes INTEGER DEFAULT 0,
                    agent_turns INTEGER DEFAULT 0,
                    semantic_retrievals INTEGER DEFAULT 0,
                    PRIMARY KEY (owner_id, date)
                );

                CREATE TABLE IF NOT EXISTS usage_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id TEXT NOT NULL,
                    run_id TEXT,
                    request_id TEXT,
                    operation TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    input_tokens INTEGER DEFAULT 0,
                    output_tokens INTEGER DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                    latency_ms REAL NOT NULL DEFAULT 0,
                    cost_usd REAL DEFAULT 0.0,
                    cost_vnd REAL,
                    usd_to_vnd_rate REAL,
                    pricing_snapshot_id TEXT,
                    usage_is_estimated INTEGER NOT NULL DEFAULT 0,
                    cost_is_estimated INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL,
                    error_type TEXT,
                    idempotency_key TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_papers_owner ON papers (owner_id);
                CREATE INDEX IF NOT EXISTS idx_passages_paper ON passages (paper_id);
                CREATE INDEX IF NOT EXISTS idx_vectors_paper ON vectors (paper_id);
                CREATE INDEX IF NOT EXISTS idx_runs_owner ON runs (owner_id);
                CREATE INDEX IF NOT EXISTS idx_runs_paper ON runs (paper_id);
                CREATE INDEX IF NOT EXISTS idx_runs_chat ON runs (chat_id, created_at);
                CREATE TABLE IF NOT EXISTS accounts (
                    account_id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                    full_name TEXT NOT NULL, phone TEXT NOT NULL, personal_info TEXT NOT NULL DEFAULT '',
                    research_interests TEXT NOT NULL, verified INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_governance (
                    account_id TEXT PRIMARY KEY,
                    role TEXT NOT NULL DEFAULT 'user',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    must_change_password INTEGER NOT NULL DEFAULT 0,
                    registration_method TEXT NOT NULL DEFAULT 'email',
                    last_active_at REAL NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0,
                    FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_account_gov_role ON account_governance (role, is_active);
                CREATE TABLE IF NOT EXISTS email_verifications (
                    challenge_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL, code_hash TEXT NOT NULL,
                    expires_at REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, sent_at REAL NOT NULL,
                    sends INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY(account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS verification_account ON email_verifications(account_id);
                CREATE TABLE IF NOT EXISTS account_sessions (
                    token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL, expires_at REAL NOT NULL,
                    FOREIGN KEY(account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS auth_throttle (
                    bucket TEXT PRIMARY KEY, attempts INTEGER NOT NULL, started_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS password_resets (
                    token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL, expires_at REAL NOT NULL,
                    FOREIGN KEY(account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS resets_account ON password_resets(account_id);
                CREATE TABLE IF NOT EXISTS email_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, email TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at REAL NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS annotations (
                    annotation_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, paper_key TEXT NOT NULL,
                    kind TEXT NOT NULL, quote TEXT NOT NULL DEFAULT '', prefix TEXT NOT NULL DEFAULT '',
                    suffix TEXT NOT NULL DEFAULT '', start_offset INTEGER, end_offset INTEGER,
                    body TEXT NOT NULL DEFAULT '', color TEXT NOT NULL DEFAULT 'amber',
                    geometry_json TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS annotations_owner_paper ON annotations(owner_id,paper_key);
                CREATE TABLE IF NOT EXISTS paper_notebooks (
                    owner_id TEXT NOT NULL, paper_key TEXT NOT NULL,
                    paper_title TEXT NOT NULL DEFAULT '', canonical_url TEXT NOT NULL DEFAULT '',
                    blocks_json TEXT NOT NULL DEFAULT '[]', preview_text TEXT NOT NULL DEFAULT '',
                    block_count INTEGER NOT NULL DEFAULT 0,
                    has_images INTEGER NOT NULL DEFAULT 0, has_sketches INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY (owner_id, paper_key)
                );
                CREATE INDEX IF NOT EXISTS idx_paper_notebooks_owner_updated ON paper_notebooks(owner_id, updated_at DESC);
                CREATE TABLE IF NOT EXISTS reading_states (
                    owner_id TEXT NOT NULL, paper_key TEXT NOT NULL, anchor TEXT NOT NULL DEFAULT '',
                    scroll_ratio REAL NOT NULL DEFAULT 0, font_size INTEGER NOT NULL DEFAULT 17,
                    updated_at TEXT NOT NULL, PRIMARY KEY(owner_id,paper_key)
                );
                CREATE TABLE IF NOT EXISTS profiles (
                    owner_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '',
                    research_area TEXT NOT NULL DEFAULT '',
                    nationality TEXT NOT NULL DEFAULT '',
                    memory_enabled INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS identities (
                    provider TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    PRIMARY KEY (provider, subject)
                );
                CREATE TABLE IF NOT EXISTS oauth_states (
                    state_hash TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    session_hash TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    redirect_uri TEXT NOT NULL,
                    verifier TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    ticket_hash TEXT UNIQUE,
                    identity_json TEXT
                );
                CREATE TABLE IF NOT EXISTS memories (
                    memory_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    text TEXT NOT NULL,
                    paper_id TEXT,
                    source_run_id TEXT,
                    source_label TEXT NOT NULL DEFAULT '',
                    source_url TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (paper_id) REFERENCES papers(paper_id) ON DELETE CASCADE,
                    FOREIGN KEY (source_run_id) REFERENCES runs(run_id) ON DELETE SET NULL
                );
                CREATE INDEX IF NOT EXISTS idx_memories_owner ON memories (owner_id, updated_at);
                CREATE TABLE IF NOT EXISTS user_limits (
                    account_id TEXT PRIMARY KEY,
                    daily_agent_turns_limit INTEGER,
                    daily_new_indexes_limit INTEGER,
                    daily_semantic_retrievals_limit INTEGER,
                    daily_token_limit INTEGER,
                    monthly_token_limit INTEGER,
                    daily_cost_limit_usd REAL,
                    monthly_cost_limit_usd REAL,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT,
                    FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS model_pricing_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    aliases_json TEXT NOT NULL DEFAULT '[]',
                    input_usd_per_1m REAL NOT NULL,
                    output_usd_per_1m REAL NOT NULL,
                    cached_input_usd_per_1m REAL,
                    reasoning_usd_per_1m REAL,
                    usd_to_vnd_rate REAL NOT NULL DEFAULT 25400.0,
                    pricing_source TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    effective_from TEXT NOT NULL,
                    effective_to TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_by TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pricing_active ON model_pricing_snapshots (is_active, provider, model);
                CREATE TABLE IF NOT EXISTS billing_settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    usd_to_vnd_rate REAL NOT NULL DEFAULT 25400.0,
                    daily_budget_usd REAL,
                    monthly_budget_usd REAL,
                    alert_threshold_pct REAL NOT NULL DEFAULT 80.0,
                    enforce_hard_cap INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT
                );
                CREATE TABLE IF NOT EXISTS admin_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_id TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_admin_audit_created ON admin_audit_logs (created_at);
            """)
            # Additive migrations: preserve existing accounts, sessions, usage, and research data.
            additions = {
                'accounts': [('username', "TEXT NOT NULL DEFAULT ''"), ('name_changed_at', 'REAL')],
                'identities': [('email', "TEXT NOT NULL DEFAULT ''")],
                'annotations': [('geometry_json', "TEXT NOT NULL DEFAULT ''")],
                'account_sessions': [('authenticated_at', 'REAL NOT NULL DEFAULT 0')],
                'email_verifications': [('context_json', "TEXT NOT NULL DEFAULT '{}'"), ('email', "TEXT NOT NULL DEFAULT ''")],
                'oauth_states': [('client_nonce_hash', "TEXT NOT NULL DEFAULT ''"),
                                 ('oidc_nonce', "TEXT NOT NULL DEFAULT ''"), ('intent', "TEXT NOT NULL DEFAULT 'login'")],
                'usage_ledger': [
                    ('request_id', 'TEXT'),
                    ('cached_tokens', 'INTEGER NOT NULL DEFAULT 0'),
                    ('reasoning_tokens', 'INTEGER NOT NULL DEFAULT 0'),
                    ('latency_ms', 'REAL NOT NULL DEFAULT 0'),
                    ('cost_vnd', 'REAL'),
                    ('usd_to_vnd_rate', 'REAL'),
                    ('pricing_snapshot_id', 'TEXT'),
                    ('usage_is_estimated', 'INTEGER NOT NULL DEFAULT 0'),
                    ('cost_is_estimated', 'INTEGER NOT NULL DEFAULT 1'),
                    ('error_type', 'TEXT'),
                    ('idempotency_key', 'TEXT'),
                ],
            }
            for table, fields in additions.items():
                present = {row['name'] for row in conn.execute(f'PRAGMA table_info({table})')}
                for name, definition in fields:
                    if name not in present:
                        conn.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')

            conn.execute("CREATE INDEX IF NOT EXISTS idx_accounts_username ON accounts (username)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_usage_ledger_idempotency ON usage_ledger (idempotency_key) WHERE idempotency_key IS NOT NULL")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_ledger_owner_created ON usage_ledger (owner_id, created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_ledger_created ON usage_ledger (created_at)")

            # Ensure every existing account has an account_governance row with accurate registration_method
            conn.execute("""
                INSERT OR IGNORE INTO account_governance (account_id, role, is_active, must_change_password, registration_method, last_active_at, updated_at)
                SELECT a.account_id,
                       'user',
                       1,
                       0,
                       CASE
                           WHEN a.password_hash = '' AND EXISTS (SELECT 1 FROM identities i WHERE i.owner_id = a.account_id)
                           THEN (SELECT i.provider FROM identities i WHERE i.owner_id = a.account_id ORDER BY i.rowid LIMIT 1)
                           ELSE 'email'
                       END,
                       a.created_at,
                       a.created_at
                FROM accounts a
            """)

            from backend.app.telemetry.pricing import seed_default_pricing
            seed_default_pricing(conn)

            # Raise existing chats' allowance without deleting usage or conversation data.
            from backend.app.core.config import CHAT_TOKEN_LIMIT
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(conversations)")}
            if "token_limit" not in columns:
                conn.execute("ALTER TABLE conversations ADD COLUMN token_limit INTEGER NOT NULL DEFAULT 50000")
            conn.execute("UPDATE conversations SET token_limit = ?, exhausted = 0 WHERE token_limit < ?", (CHAT_TOKEN_LIMIT, CHAT_TOKEN_LIMIT))
        for migration_name, migrate_fn in _MIGRATIONS:
            apply_migration(conn, target_path, migration_name, migrate_fn)


def _has_existing_data(conn: sqlite3.Connection) -> bool:
    for table in _DATA_TABLES:
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if exists and conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None:
            return True
    return False


def apply_migration(conn, db_path, name, migrate):
    """Record migrations only after completion, taking a WAL-aware preimage first."""
    has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone()
    if has_table and conn.execute('SELECT 1 FROM schema_migrations WHERE name=?', (name,)).fetchone():
        return
    conn.execute('CREATE TABLE IF NOT EXISTS schema_migrations(name TEXT PRIMARY KEY, applied_at TEXT NOT NULL, backup_path TEXT)')
    conn.commit()
    if conn.execute('SELECT 1 FROM schema_migrations WHERE name=?', (name,)).fetchone():
        return
    backup = None
    if db_path != ':memory:' and _has_existing_data(conn):
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
        backup = str(Path(db_path).parent / '.semagist-backups' / (Path(db_path).name + '.' + name + '.' + stamp + '.sqlite3'))
        backup_database(backup, db_path)
    with conn:
        migrate(conn)
        conn.execute("INSERT INTO schema_migrations VALUES(?,datetime('now'),?)", (name, backup))


def backup_database(destination: str, db_path: Optional[str] = None) -> str:
    """Take a consistent online snapshot, including committed WAL pages."""
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    import os
    # Exclusive creation prevents a racing backup from overwriting another file.
    descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    source = None
    snapshot = None
    try:
        source_path = Path(db_path or get_settings().db_path).resolve()
        source = sqlite3.connect(source_path.as_uri() + '?mode=ro', uri=True, timeout=8.0)
        source.execute("PRAGMA busy_timeout=8000;")
        snapshot = sqlite3.connect(target)
        source.backup(snapshot)
        if snapshot.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Backup integrity check failed')
        if snapshot.execute('PRAGMA foreign_key_check').fetchall():
            raise RuntimeError('Backup foreign key check failed')
    except Exception:
        if snapshot is not None:
            snapshot.close()
            snapshot = None
        if target.exists():
            target.unlink()
        raise
    finally:
        if snapshot is not None:
            snapshot.close()
        if source is not None:
            source.close()
    return str(target)


def checkpoint_database(db_path: Optional[str] = None):
    """PASSIVE never waits for active readers or truncates a live writer's WAL."""
    return tuple(get_connection(db_path).execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone())
