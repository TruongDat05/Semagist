"""Tier 1 background pre-warmer for default Discover and top STEM arXiv feeds.

Runs politely through ArxivGateway (respecting >=3s spacing and circuit breakers),
populates the shared SQLite public_search_cache once every 30-60 minutes so
thousands of users opening Discover or top STEM categories spend 0 live arXiv calls.
"""

from __future__ import annotations

import asyncio
import logging
import os

from backend.app.core.config import get_settings
from backend.app.retrieval.arxiv_gateway import gateway

from . import sources

logger = logging.getLogger(__name__)

DEFAULT_PREWARM_CATEGORIES = (
    "",
    "cs.AI",
    "cs.LG",
    "cs.CL",
    "cs.CV",
    "stat.ML",
    "quant-ph",
    "hep-th",
    "math.OC",
)


def prewarm_enabled() -> bool:
    settings = get_settings()
    if settings.mock_providers:
        return False
    raw = os.getenv("SEMAGIST_ARXIV_PREWARM", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return settings.app.environment in {"production", "beta"}


def prewarm_interval_seconds() -> int:
    raw = os.getenv("SEMAGIST_ARXIV_PREWARM_INTERVAL_SECONDS", "").strip()
    if raw:
        try:
            return max(300, min(86400, int(raw)))
        except ValueError:
            pass
    return 2700  # 45 minutes


def prewarm_categories() -> list[str]:
    raw = os.getenv("SEMAGIST_ARXIV_PREWARM_CATEGORIES", "").strip()
    if not raw:
        return list(DEFAULT_PREWARM_CATEGORIES)
    out: list[str] = []
    for part in raw.split(","):
        code = part.strip()
        if code == "__all__":
            code = ""
        if code not in out:
            out.append(code)
    return out or [""]


async def prewarm_once(
    categories: list[str] | None = None,
    *,
    page_sizes: tuple[int, ...] = (12,),
    pace_seconds: float = 0.25,
) -> dict:
    """Warm default Discover newest feeds sequentially, skipping already-fresh entries."""
    from .local_index import local_index

    if local_index().is_ready():
        return {"skipped": "local_index_ready", "warmed": 0, "fresh": 0, "errors": 0}

    targets = categories if categories is not None else prewarm_categories()
    warmed = 0
    fresh = 0
    errors = 0
    gw = gateway()

    for cat in targets:
        for size in page_sizes:
            cache_key = sources.public_arxiv_cache_key(
                "", cat, "all", 0, sort="newest", lower=None, upper=None, size=size, intro=False
            )
            existing = gw.get_public_search(cache_key)
            if existing and existing["state"] == "fresh":
                fresh += 1
                continue
            status, _items = await sources.search(
                "arxiv",
                "",
                "__prewarm__",
                cat,
                mode="all",
                offset=0,
                sort="newest",
                size=size,
                force_refresh=True,
            )
            if status in ("success", "empty"):
                warmed += 1
            elif status in ("rate_limited", "unavailable"):
                errors += 1
                # Stop early when upstream is busy or circuit breaker is open.
                return {"warmed": warmed, "fresh": fresh, "errors": errors, "stopped_on": status}
            else:
                errors += 1
            if pace_seconds > 0:
                await asyncio.sleep(pace_seconds)
    return {"warmed": warmed, "fresh": fresh, "errors": errors}


async def prewarm_loop() -> None:
    """Background daemon loop for FastAPI lifespan."""
    # Delay slightly after startup so boot completes immediately.
    await asyncio.sleep(5)
    while True:
        try:
            if prewarm_enabled():
                summary = await prewarm_once()
                if summary.get("warmed") or summary.get("errors"):
                    logger.info("arXiv Discover pre-warm cycle finished: %s", summary)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("arXiv Discover pre-warm cycle failed")
        await asyncio.sleep(prewarm_interval_seconds())
