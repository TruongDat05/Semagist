"""Only reviewed, current, action-specific observations authorize article use."""

import re
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from fastapi import HTTPException


def observation(edition, action):
    from backend.app.core.db import get_connection

    if not re.fullmatch(
        r"(?:\d{4}\.\d{4,5}|[a-zA-Z][a-zA-Z.-]*/\d{7})v[1-9]\d*", edition
    ):
        return None
    row = (
        get_connection()
        .execute(
            """SELECT * FROM rights_observations
        WHERE edition=? AND action=?""",
            (edition, action),
        )
        .fetchone()
    )

    if row is None:
        from .arxiv import observation as html_observation
        return html_observation(edition, action)
    if row["revision"] == "stem-1" and row["expires"] > time.time() and row["evidence"].startswith("https://"):
        return row
    return None


def decide(edition, action):
    from backend.app.research_metadata.schemas import AccessDecision

    row = observation(edition, action)
    if row and row["outcome"] in ("allow", "conditional", "deny"):
        return AccessDecision(
            action=action,
            outcome=row["outcome"],
            reason="reviewed",
            evidence=row["evidence"],
            expires=row["expires"],
        )
    return AccessDecision(action=action, outcome="unknown", reason="no_current_grant")


def allowed(edition, *actions):
    return all(decide(edition, a).outcome == "allow" for a in actions)


def has_operator_grant(edition, *actions):
    from backend.app.core.db import get_connection

    if not re.fullmatch(
        r"(?:\d{4}\.\d{4,5}|[a-zA-Z][a-zA-Z.-]*/\d{7})v[1-9]\d*", edition
    ):
        return False
    conn = get_connection()
    now = time.time()
    for action in actions:
        row = conn.execute(
            "SELECT * FROM rights_observations WHERE edition=? AND action=?",
            (edition, action),
        ).fetchone()
        if not (
            row
            and row["outcome"] == "allow"
            and row["revision"] == "stem-1"
            and row["expires"] > now
            and row["evidence"].startswith("https://")
        ):
            return False
    return True


def require(edition, *actions):
    if not allowed(edition, *actions):
        raise HTTPException(403, "edition_permission_required")


def owned(paper_id, owner, *actions, db_path=None):
    from backend.app.core.db import get_connection

    row = (
        get_connection(db_path)
        .execute(
            "SELECT arxiv_id,version FROM papers WHERE paper_id=? AND owner_id=?",
            (paper_id, owner),
        )
        .fetchone()
    )
    if not row:
        raise HTTPException(404, "Paper not found or unauthorized")
    require(row[0] + row[1], *actions)
    track(row[0] + row[1], *actions)


def figure(url):
    path = urlsplit(url).path
    match = re.fullmatch(r"/html/(.+?v[1-9]\d*)/[^%\\]+", path)
    if not match or any(p in {".", ".."} for p in path.split("/")):
        raise HTTPException(403, "unverified_figure_location")
    require(match[1], "fetch", "figure")
    return match[1]


# A single worker and its child tasks share a dependency set. Independent runs
# never share subjects, even when they use the same provider connection pool.
_subjects = ContextVar("paper_rights", default=None)


@contextmanager
def processing():
    token = _subjects.set(set())
    try:
        yield
    finally:
        _subjects.reset(token)


@asynccontextmanager
async def worker():
    with processing():
        yield


def track(edition, *actions):
    subjects = _subjects.get()
    if subjects is not None:
        subjects.add((edition, actions))


def recheck():
    for edition, actions in _subjects.get() or ():
        require(edition, *actions)
