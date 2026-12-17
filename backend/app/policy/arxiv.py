"""Opt-in local HTML reading and workspace access from exact arXiv edition records."""

from collections import OrderedDict
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar

from bs4 import BeautifulSoup
from fastapi import HTTPException

from backend.app.core.config import get_settings
from backend.app.core.db import get_connection

ACTIONS = ("reader", "fetch", "cache", "parse", "figure")
WORKSPACE_ACTIONS = (
    "reader",
    "fetch",
    "cache",
    "parse",
    "figure",
    "quote",
    "index",
    "embed",
    "ai",
    "external",
)
_current = ContextVar("arxiv_html_license", default=None)
_verified_licenses: OrderedDict[str, tuple[str, float]] = OrderedDict()
_MAX_VERIFIED = 512


def enabled():
    return (os.getenv("SEMAGIST_STEM_CC_READER", "").lower() == "true"
            and get_settings().app.environment in ("development", "beta"))


def workspace_enabled():
    return os.getenv("SEMAGIST_ARXIV_WORKSPACE_ACCESS", "").lower() == "true"


def license_url(body, *, allow_all_arxiv: bool = False):
    links = BeautifulSoup(body, "html.parser").select(".abs-license a[href]")
    if len(links) != 1:
        return None
    href = links[0]["href"].replace("http://", "https://", 1).rstrip("/") + "/"
    if href in ("https://creativecommons.org/licenses/by/4.0/",
                "https://creativecommons.org/publicdomain/zero/1.0/"):
        return href
    if allow_all_arxiv and (
        href.startswith("https://arxiv.org/licenses/")
        or href.startswith("https://creativecommons.org/")
    ):
        return href
    return None


def _remember_verified(edition: str, evidence: str, expires: float) -> None:
    _verified_licenses[edition] = (evidence, expires)
    _verified_licenses.move_to_end(edition)
    while len(_verified_licenses) > _MAX_VERIFIED:
        _verified_licenses.popitem(last=False)


async def resolve(edition):
    from backend.app.catalog import abstract_record

    if not enabled() or not re.search(r"v[1-9]\d*$", edition):
        return None
    # Never replace an operator decision, even a partial or expired one.
    if get_connection().execute(
        "SELECT 1 FROM rights_observations WHERE edition=? AND action IN ('reader','fetch','cache','parse','figure')",
        (edition,),
    ).fetchone():
        return None
    try:
        paper, record = await abstract_record(edition)
    except (HTTPException, ValueError):
        return None
    expires = record.fetched_at + 86400
    if (not paper.authors or paper.html_url != f"https://arxiv.org/html/{edition}"
            or record.state == "stale" or expires <= time.time()):
        return None
    license = license_url(record.body)
    return (paper, license, expires) if license else None


async def resolve_workspace(edition):
    """Verify exact arXiv HTML availability and record its official license for workspace access."""
    from backend.app.catalog import abstract_record

    if not workspace_enabled():
        return None
    paper, record = await abstract_record(edition)
    if not paper.html_url or paper.html_url != f"https://arxiv.org/html/{paper.id}":
        raise HTTPException(404, "html_unavailable")
    expires = max(record.fetched_at + 86400, time.time() + 3600)
    lic = license_url(record.body, allow_all_arxiv=True)
    evidence = lic or f"https://arxiv.org/abs/{paper.id}"
    _remember_verified(paper.id, evidence, expires)
    return (paper, lic, expires)


@contextmanager
def reading(proof):
    token = _current.set(proof)
    try:
        yield
    finally:
        _current.reset(token)


def observation(edition, action):
    proof = _current.get()
    if proof and action in ACTIONS and proof[0].id == edition and proof[2] > time.time():
        return {"outcome": "allow", "evidence": proof[1], "expires": proof[2]}
    if workspace_enabled() and action in WORKSPACE_ACTIONS:
        cached = _verified_licenses.get(edition)
        now = time.time()
        if cached and cached[1] > now:
            return {"outcome": "allow", "evidence": cached[0], "expires": cached[1]}
        return {
            "outcome": "allow",
            "evidence": f"https://arxiv.org/abs/{edition}",
            "expires": now + 3600,
        }
    return None
