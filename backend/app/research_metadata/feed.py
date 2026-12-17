"""On-demand, opt-in arXiv searches. There is no background delivery."""

import secrets

from fastapi import HTTPException

from backend.app.core.db import get_connection, transaction

from . import sources, store


def migrate(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS saved_searches(
        owner TEXT,id TEXT,query TEXT NOT NULL,PRIMARY KEY(owner,id),UNIQUE(owner,query));
    CREATE TABLE IF NOT EXISTS feed_items(
        owner TEXT,id TEXT,version_id TEXT NOT NULL REFERENCES work_versions,
        dismissed INTEGER DEFAULT 0,PRIMARY KEY(owner,id),UNIQUE(owner,version_id));
    CREATE TABLE IF NOT EXISTS feed_matches(
        owner TEXT,id TEXT,search TEXT,PRIMARY KEY(owner,id,search),
        FOREIGN KEY(owner,id) REFERENCES feed_items(owner,id),
        FOREIGN KEY(owner,search) REFERENCES saved_searches(owner,id) ON DELETE CASCADE);
    """)


def subscriptions(owner):
    return [
        dict(row)
        for row in get_connection().execute(
            "SELECT id,query FROM saved_searches WHERE owner=?", (owner,)
        )
    ]


def follow(owner, query):
    query = " ".join(query.split())
    if not query:
        raise HTTPException(422, "invalid_query")
    with transaction() as db:
        searches = subscriptions(owner)
        for existing in searches:
            if existing["query"] == query:
                return existing
        if len(searches) >= 12:
            raise HTTPException(409, "search_limit")
        key = secrets.token_hex(16)
        db.execute("INSERT INTO saved_searches VALUES(?,?,?)", (owner, key, query))
        return {"id": key, "query": query}


async def refresh(owner):
    from .schemas import CODES

    results = {}
    for entry in subscriptions(owner):
        key = entry["id"]
        query = entry["query"]
        if query in CODES:
            status, items = await sources.search("arxiv", "", owner, field=query, sort="newest")
        else:
            status, items = await sources.search("arxiv", query, owner, sort="newest")
        results[key] = status
        for item in items:
            store.register(item)
        with transaction() as db:
            if not db.execute(
                "SELECT 1 FROM saved_searches WHERE owner=? AND id=?", (owner, key)
            ).fetchone():
                continue
            for item in items:
                db.execute(
                    "INSERT OR IGNORE INTO feed_items(owner,id,version_id) VALUES(?,?,?)",
                    (owner, secrets.token_hex(16), item.version.id),
                )
                db.execute(
                    """INSERT OR IGNORE INTO feed_matches SELECT owner,id,? FROM feed_items
                    WHERE owner=? AND version_id=?""",
                    (key, owner, item.version.id),
                )
    return results


def events(owner):
    return [
        dict(row)
        for row in get_connection().execute(
            """
        SELECT f.id,f.version_id,min(s.query) reason FROM feed_items f JOIN feed_matches m USING(owner,id)
        JOIN saved_searches s ON s.owner=m.owner AND s.id=m.search JOIN work_versions v ON v.id=f.version_id
        WHERE f.owner=? AND f.dismissed=0
        GROUP BY f.id ORDER BY json_extract(v.payload, '$.published') DESC, f.rowid DESC LIMIT 100""",
            (owner,),
        )
    ]
