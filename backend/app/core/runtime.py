"""Bounded single-process runtime policy and portable resource observations."""
import json
import os
import time
from pathlib import Path

from backend.app.core.db import get_connection

DEFAULTS = dict(max_active_runs=8, max_runs_per_user=2, max_sse_per_user=4,
                sse_queue_size=128, sse_history_size=256)


def migrate_runtime(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS runtime_settings (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS user_feedback (
            id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, run_id TEXT,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5), comment TEXT NOT NULL,
            vote TEXT CHECK(vote IN ('like', 'dislike')),
            created_at REAL NOT NULL,
            updated_at REAL);
        CREATE INDEX IF NOT EXISTS idx_feedback_owner ON user_feedback(owner_id,created_at);
        CREATE INDEX IF NOT EXISTS idx_feedback_run ON user_feedback(run_id,owner_id);
        CREATE INDEX IF NOT EXISTS idx_runs_active ON runs(status,owner_id);
    """)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(user_feedback)").fetchall()}
    if "vote" not in cols:
        conn.execute("ALTER TABLE user_feedback ADD COLUMN vote TEXT CHECK(vote IN ('like', 'dislike'))")
    if "updated_at" not in cols:
        conn.execute("ALTER TABLE user_feedback ADD COLUMN updated_at REAL")
    conn.execute('INSERT OR IGNORE INTO runtime_settings VALUES(1,?)', (json.dumps(DEFAULTS),))


def runtime_policy():
    row = get_connection().execute('SELECT value FROM runtime_settings WHERE id=1').fetchone()
    return {**DEFAULTS, **(json.loads(row[0]) if row else {}), **runtime_overrides()}


def runtime_overrides():
    """Deployment limits take precedence without rewriting saved Admin settings."""
    from backend.app.core.config import get_settings
    capacity = get_settings().capacity
    return {key: getattr(capacity, key) for key in
            ('max_active_runs', 'max_runs_per_user', 'max_sse_per_user')
            if getattr(capacity, key) is not None}


def resources():
    import psutil
    from backend.app.agent.runs import _active_run_tasks, _run_event_listeners
    from backend.app.core.config import get_settings
    process = psutil.Process(os.getpid())
    path = Path(get_settings().db_path)
    disk = psutil.disk_usage(str(path.resolve().parent))
    return dict(observed_at=time.time(), platform=os.name, rss_bytes=process.memory_info().rss,
                available_ram_bytes=psutil.virtual_memory().available,
                ssd_used_bytes=disk.used, ssd_free_bytes=disk.free,
                database_bytes=path.stat().st_size if path.exists() else 0,
                wal_bytes=Path(str(path)+'-wal').stat().st_size if Path(str(path)+'-wal').exists() else 0,
                active_runs=sum(1 for task in _active_run_tasks.values() if not task.done()),
                sse_connections=sum(map(len,_run_event_listeners.values())))
