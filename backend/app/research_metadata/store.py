"""Additive edition registry. Do not merge by title or secondary DOI."""

import hashlib
import re

from backend.app.core.db import get_connection, transaction

from .schemas import ResearchWorkSummary


def migrate(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS research_works(work_id TEXT PRIMARY KEY,title TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS work_versions(
      id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES research_works,
      source TEXT NOT NULL, external_id TEXT NOT NULL, payload TEXT NOT NULL,
      observed_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(source,external_id));
    CREATE INDEX IF NOT EXISTS versions_by_work ON work_versions(work_id);
    CREATE TABLE IF NOT EXISTS source_records(
      version_id TEXT REFERENCES work_versions, digest TEXT, payload TEXT NOT NULL,
      observed_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(version_id,digest));
    CREATE TABLE IF NOT EXISTS legacy_paper_mappings(
      paper_key TEXT PRIMARY KEY,version_id TEXT NOT NULL UNIQUE REFERENCES work_versions);
    CREATE TABLE IF NOT EXISTS rights_observations(
      edition TEXT,action TEXT,evidence TEXT NOT NULL,revision TEXT NOT NULL,
      outcome TEXT NOT NULL,expires REAL NOT NULL,PRIMARY KEY(edition,action));
    CREATE TABLE IF NOT EXISTS library_items(
      owner TEXT,version_id TEXT REFERENCES work_versions,revision INTEGER NOT NULL,
      deleted INTEGER NOT NULL,status TEXT NOT NULL,tags TEXT NOT NULL,collection TEXT NOT NULL,
      saved_at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(owner,version_id));
    CREATE TABLE IF NOT EXISTS library_sync_events(
      seq INTEGER PRIMARY KEY AUTOINCREMENT,owner TEXT NOT NULL,op TEXT NOT NULL,
      intent TEXT NOT NULL,result TEXT NOT NULL, UNIQUE(owner,op));
    CREATE INDEX IF NOT EXISTS changes_by_owner ON library_sync_events(owner,seq);
    """)


def register(item):
    v = item.version
    source = item.record.source
    payload = item.model_dump_json(exclude={"access"})
    digest = hashlib.sha256(payload.encode()).hexdigest()
    with transaction() as db:
        db.execute(
            "INSERT OR IGNORE INTO research_works VALUES(?,?)",
            (item.work_id, item.title),
        )
        db.execute(
            "INSERT OR IGNORE INTO work_versions(id,work_id,source,external_id,payload) VALUES(?,?,?,?,?)",
            (v.id, item.work_id, source, v.external_id, payload),
        )
        row = db.execute(
            "SELECT work_id,source,external_id FROM work_versions WHERE id=?", (v.id,)
        ).fetchone()
        if not row or tuple(row) != (item.work_id, source, v.external_id):
            raise ValueError("identifier_conflict")
        db.execute(
            "INSERT OR IGNORE INTO source_records(version_id,digest,payload) VALUES(?,?,?)",
            (v.id, digest, payload),
        )
        db.execute(
            "UPDATE work_versions SET payload=?,observed_at=CURRENT_TIMESTAMP WHERE id=?",
            (payload, v.id),
        )
        if source == "arxiv" and re.search(r"v\d+$", v.external_id):
            db.execute(
                "INSERT OR IGNORE INTO legacy_paper_mappings VALUES(?,?)",
                (v.external_id, v.id),
            )
            if resolve(v.external_id) != v.id:
                raise ValueError("mapping_conflict")


def resolve(key):
    row = (
        get_connection()
        .execute(
            "SELECT version_id FROM legacy_paper_mappings WHERE paper_key=?", (key,)
        )
        .fetchone()
    )
    return row[0] if row else None


def read(version_id):
    row = (
        get_connection()
        .execute("SELECT payload FROM work_versions WHERE id=?", (version_id,))
        .fetchone()
    )
    return ResearchWorkSummary.model_validate_json(row[0]) if row else None
