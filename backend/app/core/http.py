"""Reuse one bounded connection pool for a logical asynchronous operation."""
from __future__ import annotations

from contextlib import asynccontextmanager
from contextvars import ContextVar
from functools import wraps
from dataclasses import dataclass

import httpx


def retry_delay(response: httpx.Response | None, attempt: int, maximum: float = 30) -> float | None:
    """Bounded backoff respecting both Retry-After encodings; None means defer."""
    from email.utils import parsedate_to_datetime
    import time
    delay = float(2 ** attempt)
    value = response.headers.get('retry-after') if response is not None else None
    if value:
        try:
            delay = max(delay, float(value))
        except ValueError:
            try:
                delay = max(delay, parsedate_to_datetime(value).timestamp() - time.time())
            except (ValueError, TypeError, OverflowError):
                pass
    return delay if delay <= maximum else None


@dataclass
class _Pool:
    client: httpx.AsyncClient | None
    users: int = 1


_client: ContextVar[_Pool | None] = ContextVar('source_http_client', default=None)


def retain_session() -> _Pool | None:
    pool = _client.get()
    if pool is not None:
        pool.users += 1
    return pool


async def release_session(pool: _Pool | None) -> None:
    if pool is not None:
        pool.users -= 1
        if not pool.users and pool.client is not None:
            await pool.client.__aexit__(None, None, None)


@asynccontextmanager
async def http_session():
    async with _operation_scope() as pool:
        if pool.client is None:
            client = httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=5.0), follow_redirects=False,
                                       limits=httpx.Limits(max_connections=16, max_keepalive_connections=8))
            await client.__aenter__()
            pool.client = client
        yield pool.client


@asynccontextmanager
async def _operation_scope():
    pool = retain_session()
    token = None
    if pool is None:
        pool = _Pool(None)
        token = _client.set(pool)
    try:
        yield pool
    finally:
        if token is not None:
            _client.reset(token)
        await release_session(pool)


def pooled_http(function):
    @wraps(function)
    async def wrapped(*args, **kwargs):
        async with _operation_scope():
            return await function(*args, **kwargs)
    return wrapped
