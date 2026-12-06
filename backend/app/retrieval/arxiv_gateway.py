"""Public arXiv metadata cache and cross-process request coordination.

Production and beta on this host share only public source documents, counters,
queue tickets and leases. Account data never enters this database. SQLite leases
coordinate both processes without Redis or a second worker service.
"""
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
import asyncio
import math
import json
import secrets
import sqlite3
import time
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.config import get_settings

class ArxivPolicy(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    api_interval_seconds: float = Field(default=3, ge=3, le=60)
    html_interval_seconds: float = Field(default=1, ge=1, le=10)
    queue_limit: int = Field(default=24, ge=4, le=128)
    queue_timeout_seconds: float = Field(default=6, ge=1, le=25)
    search_timeout_seconds: float = Field(default=20, ge=5, le=45)
    metadata_ttl_seconds: int = Field(default=21600, ge=300, le=86400)
    page_ttl_seconds: int = Field(default=600, ge=60, le=1800)


API_INTERVAL = 3.0
HTML_INTERVAL = 1.0
QUEUE_LIMIT = 64
QUEUE_TIMEOUT = 25.0
LEASE_SECONDS = 90.0
_METADATA_PREFIXES = ('https://export.arxiv.org/api/', 'https://arxiv.org/api/',
                      'https://arxiv.org/abs/', 'https://arxiv.org/search/',
                      'https://arxiv.org/list/')


def canonical_key(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True))), ''))


def source_scope(url: str) -> str:
    parts = urlsplit(url)
    if parts.path == '/api/query':
        return 'api'
    if parts.path.startswith('/search/'):
        return 'search'
    return 'html'


def gateway_path() -> Path:
    settings = get_settings()
    app_db = Path(settings.db_path).resolve()
    if settings.app.environment in {'production', 'beta'}:
        return app_db.parent.parent / 'arxiv' / 'gateway.sqlite3'
    # Tests and development never open the live shared cache.
    return app_db.with_name(app_db.stem + '-arxiv.sqlite3')


class ArxivGateway:
    def __init__(self, path: Path):
        self.path = path
        self._ready = False

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        conn = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            if not self._ready:
                conn.execute('PRAGMA journal_mode=WAL')
                conn.executescript('''
                    CREATE TABLE IF NOT EXISTS policy (
                      id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS metadata (
                      cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at REAL NOT NULL);
                    CREATE TABLE IF NOT EXISTS verified_papers (
                      paper_id TEXT PRIMARY KEY, title_key TEXT NOT NULL,
                      payload TEXT NOT NULL, fetched_at REAL NOT NULL);
                    CREATE INDEX IF NOT EXISTS idx_arxiv_verified_title ON verified_papers(title_key);
                    CREATE TABLE IF NOT EXISTS gate (
                      scope TEXT PRIMARY KEY, next_at REAL NOT NULL DEFAULT 0,
                      lease TEXT, lease_until REAL NOT NULL DEFAULT 0,
                      open_until REAL NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
                      last_status TEXT);
                    CREATE TABLE IF NOT EXISTS queue (
                      sequence INTEGER PRIMARY KEY AUTOINCREMENT, ticket TEXT UNIQUE NOT NULL,
                      scope TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL);
                    CREATE TABLE IF NOT EXISTS counters (
                      bucket INTEGER NOT NULL, scope TEXT NOT NULL, metric TEXT NOT NULL,
                      value INTEGER NOT NULL, PRIMARY KEY(bucket,scope,metric));
                ''')
                self.path.chmod(0o600)
                self._ready = True
            yield conn
        finally:
            conn.close()

    def policy(self) -> ArxivPolicy:
        with self.db() as conn:
            row = conn.execute('SELECT value FROM policy WHERE id=1').fetchone()
        return ArxivPolicy.model_validate_json(row['value']) if row else ArxivPolicy()

    def configure(self, value: ArxivPolicy) -> None:
        with self.db() as conn:
            conn.execute('INSERT INTO policy VALUES (1,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value',
                         (value.model_dump_json(),))

    @staticmethod
    def _count(conn, scope, metric, amount=1):
        bucket = int(time.time() // 3600) * 3600
        conn.execute('''INSERT INTO counters VALUES (?,?,?,?)
            ON CONFLICT(bucket,scope,metric) DO UPDATE SET value=value+excluded.value''',
                     (bucket, scope, metric, amount))
        conn.execute('DELETE FROM counters WHERE bucket < ?', (bucket - 7 * 86400,))

    def count(self, url, metric):
        with self.db() as conn:
            self._count(conn, source_scope(url), metric)

    def cached(self, key):
        if not key.startswith(_METADATA_PREFIXES):
            return None
        key = canonical_key(key)
        with self.db() as conn:
            row = conn.execute('SELECT payload,fetched_at FROM metadata WHERE cache_key=?', (key,)).fetchone()
        return dict(row) if row else None

    def store(self, key, payload, fetched_at):
        if not key.startswith(_METADATA_PREFIXES):
            return
        key = canonical_key(key)
        with self.db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('''INSERT INTO metadata VALUES (?,?,?) ON CONFLICT(cache_key)
                DO UPDATE SET payload=excluded.payload,fetched_at=excluded.fetched_at
                WHERE excluded.fetched_at >= metadata.fetched_at''', (key, payload, fetched_at))
            conn.execute('DELETE FROM metadata WHERE cache_key IN (SELECT cache_key FROM metadata ORDER BY fetched_at DESC LIMIT -1 OFFSET 1024)')
            while conn.execute('SELECT COALESCE(SUM(LENGTH(CAST(payload AS BLOB))),0) FROM metadata').fetchone()[0] > 32 * 1024**2:
                conn.execute('DELETE FROM metadata WHERE cache_key=(SELECT cache_key FROM metadata ORDER BY fetched_at LIMIT 1)')
            conn.execute('COMMIT')

    def remember_paper(self, paper: dict, title_key: str, fetched_at: float):
        # Called only after catalog verifies an exact official HTML edition.
        # Extension DOM and owner data have no writer into this index.
        if paper.get('html_url') != 'https://arxiv.org/html/' + paper.get('id', ''):
            return
        with self.db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('''INSERT INTO verified_papers VALUES (?,?,?,?) ON CONFLICT(paper_id)
                DO UPDATE SET title_key=excluded.title_key,payload=excluded.payload,fetched_at=excluded.fetched_at
                WHERE excluded.fetched_at >= verified_papers.fetched_at''',
                         (paper['id'], title_key, json.dumps(paper), fetched_at))
            conn.execute('DELETE FROM verified_papers WHERE paper_id IN (SELECT paper_id FROM verified_papers ORDER BY fetched_at DESC LIMIT -1 OFFSET 1024)')
            while conn.execute('SELECT COALESCE(SUM(LENGTH(CAST(payload AS BLOB))),0) FROM verified_papers').fetchone()[0] > 8*1024**2:
                conn.execute('DELETE FROM verified_papers WHERE paper_id=(SELECT paper_id FROM verified_papers ORDER BY fetched_at LIMIT 1)')
            conn.execute('COMMIT')

    def exact_titles(self, title_key: str):
        with self.db() as conn:
            rows = conn.execute('SELECT payload,fetched_at FROM verified_papers WHERE title_key=? AND fetched_at>? ORDER BY fetched_at DESC LIMIT 20',
                                (title_key, time.time()-86400)).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _unavailable(seconds=3, detail='arXiv is temporarily unavailable. Please retry in a moment.'):
        return HTTPException(503, detail, headers={'Retry-After': str(max(1, math.ceil(seconds)))})

    @asynccontextmanager
    async def slot(self, url):
        scope = source_scope(url)
        policy = self.policy()
        # Tests explicitly replace these constants; production values always
        # pass the validated shared policy, including the minimum API interval.
        interval = (policy.api_interval_seconds if API_INTERVAL == 3 else API_INTERVAL) if scope == 'api' else (policy.html_interval_seconds if HTML_INTERVAL == 1 else HTML_INTERVAL)
        queue_limit = policy.queue_limit if QUEUE_LIMIT == 64 else QUEUE_LIMIT
        queue_timeout = policy.queue_timeout_seconds if QUEUE_TIMEOUT == 25 else QUEUE_TIMEOUT
        ticket = secrets.token_hex(16)
        started = time.monotonic()
        acquired = False
        try:
            with self.db() as conn:
                conn.execute('BEGIN IMMEDIATE')
                now = time.time()
                conn.execute('DELETE FROM queue WHERE expires_at <= ?', (now,))
                conn.execute('INSERT OR IGNORE INTO gate(scope) VALUES (?)', (scope,))
                gate = conn.execute('SELECT * FROM gate WHERE scope=?', (scope,)).fetchone()
                if gate['open_until'] > now:
                    self._count(conn, scope, 'circuit_rejected')
                    conn.execute('COMMIT')
                    raise self._unavailable(gate['open_until'] - now)
                if conn.execute('SELECT COUNT(*) FROM queue WHERE scope=?', (scope,)).fetchone()[0] >= queue_limit:
                    self._count(conn, scope, 'queue_rejected')
                    conn.execute('COMMIT')
                    raise self._unavailable(interval, 'arXiv request queue is full. Please retry shortly.')
                conn.execute('INSERT INTO queue(ticket,scope,created_at,expires_at) VALUES (?,?,?,?)',
                             (ticket, scope, now, now + queue_timeout + 5))
                self._count(conn, scope, 'queued')
                conn.execute('COMMIT')
            while not acquired:
                with self.db() as conn:
                    conn.execute('BEGIN IMMEDIATE')
                    now = time.time()
                    gate = conn.execute('SELECT * FROM gate WHERE scope=?', (scope,)).fetchone()
                    first = conn.execute('SELECT ticket FROM queue WHERE scope=? AND expires_at>? ORDER BY sequence LIMIT 1', (scope, now)).fetchone()
                    if gate['open_until'] > now:
                        self._count(conn, scope, 'circuit_rejected')
                        conn.execute('COMMIT')
                        raise self._unavailable(gate['open_until'] - now)
                    if first and first['ticket'] == ticket and gate['lease_until'] <= now and gate['next_at'] <= now:
                        conn.execute('UPDATE gate SET lease=?,lease_until=?,next_at=? WHERE scope=?',
                                     (ticket, now + LEASE_SECONDS, now + interval, scope))
                        conn.execute('DELETE FROM queue WHERE ticket=?', (ticket,))
                        conn.execute('COMMIT')
                        acquired = True
                    else:
                        conn.execute('COMMIT')
                if not acquired:
                    if time.monotonic() - started >= queue_timeout:
                        self.count(url, 'queue_timeout')
                        raise self._unavailable(interval, 'arXiv request queue wait expired. Please retry shortly.')
                    await asyncio.sleep(.1)
            yield
        finally:
            # Synchronous cleanup also executes while a consumer is cancelled.
            with self.db() as conn:
                conn.execute('DELETE FROM queue WHERE ticket=?', (ticket,))
                if acquired:
                    conn.execute('UPDATE gate SET lease=NULL,lease_until=0 WHERE scope=? AND lease=?', (scope, ticket))

    def response(self, url, status, retry_after=None):
        scope = source_scope(url)
        with self.db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self._count(conn, scope, 'http_' + str(status))
            self._count(conn, scope, 'requests')
            conn.execute('INSERT OR IGNORE INTO gate(scope) VALUES (?)', (scope,))
            if status in {403, 429, 500, 502, 503, 504} or status == 'transport_error':
                failures = conn.execute('SELECT failures FROM gate WHERE scope=?', (scope,)).fetchone()[0] + 1
                base = 60 if status in {403, 429} else 10
                delay = min(1800, base * 2 ** min(failures - 1, 6))
                if retry_after is not None:
                    delay = max(delay, min(86400, retry_after))
                open_until = time.time() + delay if status in {403, 429} or failures >= 3 else 0
                conn.execute('UPDATE gate SET failures=?,open_until=?,last_status=? WHERE scope=?',
                             (failures, open_until, str(status), scope))
            elif isinstance(status, int) and status < 400:
                conn.execute('UPDATE gate SET failures=0,open_until=0,last_status=? WHERE scope=?', (str(status), scope))
            else:
                conn.execute('UPDATE gate SET last_status=? WHERE scope=?', (str(status), scope))
            conn.execute('COMMIT')

    def snapshot(self):
        with self.db() as conn:
            now = time.time()
            totals = {row['metric']: row['total'] for row in conn.execute('SELECT metric,SUM(value) AS total FROM counters WHERE bucket>=? GROUP BY metric', (now - 86400,))}
            scopes = [dict(row) for row in conn.execute('''SELECT g.scope,g.open_until,g.failures,g.last_status,g.next_at,
                CASE WHEN g.lease_until>? THEN 1 ELSE 0 END AS active,
                (SELECT COUNT(*) FROM queue q WHERE q.scope=g.scope AND q.expires_at>?) AS queue_length
                FROM gate g''', (now, now))]
            cache = conn.execute('SELECT COUNT(*),COALESCE(SUM(LENGTH(CAST(payload AS BLOB))),0) FROM metadata').fetchone()
        hits, misses = totals.get('cache_hit', 0), totals.get('cache_miss', 0)
        policy = self.policy()
        return {'window_hours': 24, 'requests': totals.get('requests', 0), 'cache_hits': hits, 'cache_misses': misses,
                'cache_hit_rate': hits / (hits + misses) if hits + misses else None,
                'stale_served': totals.get('stale_served', 0), 'deduplicated': totals.get('deduplicated', 0),
                'queue_length': sum(scope['queue_length'] for scope in scopes),
                'queue_rejected': totals.get('queue_rejected', 0), 'queue_timeout': totals.get('queue_timeout', 0),
                'http_statuses': {key[5:]: value for key, value in totals.items() if key.startswith('http_')},
                'cache_entries': cache[0], 'cache_bytes': cache[1], 'scopes': scopes,
                'api_interval_seconds': policy.api_interval_seconds, 'queue_limit_per_scope': policy.queue_limit,
                'policy': policy.model_dump(),
                'scope': 'host-wide production and beta' if get_settings().app.environment in {'production','beta'} else 'isolated development'}


_GATEWAYS: dict[str, ArxivGateway] = {}


def gateway() -> ArxivGateway:
    path = gateway_path()
    return _GATEWAYS.setdefault(str(path), ArxivGateway(path))
