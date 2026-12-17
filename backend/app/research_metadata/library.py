"""A command replaces the state of a single saved edition at a known revision."""

import json
from datetime import UTC
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.db import get_connection, transaction

from . import store


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str = Field(min_length=1, max_length=96)
    version_id: str = Field(pattern=r"^v_[a-f0-9]{32}$")
    revision: int = Field(ge=0, le=2**53)
    deleted: bool = False
    tags: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default_factory=list, max_length=32
    )
    collection: str = Field("", max_length=96)
    status: Literal["unread", "reading", "completed", "archived"] = "unread"


def apply(owner, command, *, saved_at=None):
    intent = command.model_dump_json()
    key = (owner, command.version_id)
    with transaction() as db:
        event = db.execute(
            "SELECT * FROM library_sync_events WHERE owner=? AND op=?",
            (owner, command.op),
        ).fetchone()
        if event:
            if event["intent"] != intent:
                raise HTTPException(409, "operation_conflict")
            return {**json.loads(event["result"]), "seq": event["seq"]}
        if not store.read(command.version_id):
            raise HTTPException(404, "unknown_version")
        row = db.execute(
            "SELECT revision FROM library_items WHERE owner=? AND version_id=?", key
        ).fetchone()
        if (row[0] if row else 0) != command.revision or (not row and command.deleted):
            raise HTTPException(409, "revision_conflict")
        result = command.model_dump()
        result["revision"] += 1
        db.execute(
            """INSERT INTO library_items(owner,version_id,revision,deleted,status,tags,collection)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner,version_id) DO UPDATE SET
            revision=excluded.revision,deleted=excluded.deleted,status=excluded.status,
            tags=excluded.tags,collection=excluded.collection""",
            (
                *key,
                result["revision"],
                command.deleted,
                command.status,
                json.dumps(command.tags),
                command.collection,
            ),
        )
        if saved_at:
            db.execute(
                "UPDATE library_items SET saved_at=? WHERE owner=? AND version_id=?",
                (saved_at, *key),
            )
            result["saved_at"] = saved_at
        result["seq"] = db.execute(
            "INSERT INTO library_sync_events(owner,op,intent,result) VALUES(?,?,?,?)",
            (owner, command.op, intent, json.dumps(result)),
        ).lastrowid
        return result


def changes(owner, since):
    return [
        {**json.loads(r["result"]), "seq": r["seq"]}
        for r in get_connection().execute(
            "SELECT seq,result FROM library_sync_events WHERE owner=? AND seq>? ORDER BY seq LIMIT 100",
            (owner, since),
        )
    ]


def migrate_progress(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS reading_progress(
      owner TEXT,version_id TEXT REFERENCES work_versions,content_hash TEXT,
      furthest REAL NOT NULL,updated_at TEXT,PRIMARY KEY(owner,version_id));
    CREATE TABLE IF NOT EXISTS stem_quota(source TEXT PRIMARY KEY, until REAL, day INTEGER, attempts INTEGER);
    """)


class Position(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    anchor: str = Field("", max_length=256, pattern=r"^[A-Za-z0-9_.:-]*$")
    scroll_ratio: float = Field(ge=0, le=1)
    font_size: int = Field(17, ge=12, le=28)
    base: str | None = Field(max_length=64)
    content_hash: str = Field(pattern="^[a-f0-9]{64}$")


def progress(owner, item, change=None):
    from datetime import datetime

    from backend.app.routes.annotations import get_reading_state

    key = item.version.external_id
    id = item.version.id
    if store.resolve(key) != id:
        raise HTTPException(409, "unresolved_edition")
    with transaction() as db:
        state = get_reading_state(key, owner).model_dump()
        row = db.execute(
            "SELECT * FROM reading_progress WHERE owner=? AND version_id=?", (owner, id)
        ).fetchone()
        state["furthest"] = max(state["scroll_ratio"], row["furthest"] if row else 0)
        state["content_hash"] = (
            row["content_hash"]
            if row and row["updated_at"] == state["updated_at"]
            else None
        )
        if change is None:
            return state
        if change.base != state["updated_at"] or state["content_hash"] not in (
            None,
            change.content_hash,
        ):
            raise HTTPException(409, "progress_conflict")
        stamp = datetime.now(UTC).isoformat()
        state.update(
            change.model_dump(exclude={"base"}),
            updated_at=stamp,
            furthest=max(change.scroll_ratio, state["furthest"]),
        )
        db.execute(
            """INSERT INTO reading_states(owner_id,paper_key,anchor,scroll_ratio,font_size,updated_at)
            VALUES(?,?,?,?,?,?) ON CONFLICT(owner_id,paper_key) DO UPDATE SET anchor=excluded.anchor,
            scroll_ratio=excluded.scroll_ratio,font_size=excluded.font_size,updated_at=excluded.updated_at""",
            (owner, key, change.anchor, change.scroll_ratio, change.font_size, stamp),
        )
        db.execute(
            "INSERT OR REPLACE INTO reading_progress VALUES(?,?,?,?,?)",
            (owner, id, change.content_hash, state["furthest"], stamp),
        )
        return state


class LegacyRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(max_length=120)
    saved_at: str = Field(max_length=64)


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch: str = Field(min_length=1, max_length=96)
    records: list[LegacyRecord] = Field(min_length=1, max_length=100)
    digest: str | None = Field(None, max_length=64)


def reconcile(owner, batch, confirm=False):
    from datetime import datetime
    from hashlib import sha256

    digest = sha256(
        json.dumps(
            [owner, batch.model_dump(exclude={"digest"})], sort_keys=True
        ).encode()
    ).hexdigest()
    if confirm and digest != batch.digest:
        raise HTTPException(409, "preview_changed")
    states = []
    for i, record in enumerate(batch.records):
        version = store.resolve(record.key)
        try:
            datetime.fromisoformat(record.saved_at)
        except ValueError:
            version = None
        if not version:
            states.append("unresolved")
            continue
        current = (
            get_connection()
            .execute(
                "SELECT deleted FROM library_items WHERE owner=? AND version_id=?",
                (owner, version),
            )
            .fetchone()
        )
        if current:
            states.append("removed" if current[0] else "existing")
        elif not confirm:
            states.append("ready")
        else:
            try:
                apply(
                    owner,
                    Command(op=f"import-{digest}-{i}", version_id=version, revision=0),
                    saved_at=record.saved_at,
                )
                states.append("imported")
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
                states.append("conflict")
    return {"digest": digest, "states": states}
