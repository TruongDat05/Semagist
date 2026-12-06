"""Cloudflare Turnstile Siteverify validation and single-use replay protection."""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, Request

from backend.app.core.config import Settings, extract_host_header, get_settings, resolve_client_ip
from backend.app.core.db import transaction

logger = logging.getLogger(__name__)

TURNSTILE_SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TURNSTILE_TOKEN_TTL_SECONDS = 300.0
TURNSTILE_CLOCK_SKEW_SECONDS = 30.0
TURNSTILE_REPLAY_RETENTION_SECONDS = 360.0
TURNSTILE_TIMEOUT_SECONDS = 8.0


def turnstile_public_config(settings: Settings | None = None) -> dict[str, object]:
    """Return non-secret Turnstile configuration for the authentication UI."""
    cfg = settings or get_settings()
    enabled = bool(cfg.turnstile_enabled)
    configured = bool(cfg.turnstile_site_key and cfg.turnstile_secret_key)
    return {
        "enabled": enabled,
        "site_key": cfg.turnstile_site_key if (enabled and configured) else "",
        "configured": configured if enabled else True,
    }


def _url_hostname(raw_url: str) -> str | None:
    try:
        host = urlsplit((raw_url or "").strip()).hostname
        return host.lower() if host else None
    except ValueError:
        return None


def _matches_host_pattern(hostname: str, pattern: str) -> bool:
    candidate = (pattern or "").strip().lower()
    if not candidate:
        return False
    if candidate == hostname:
        return True
    return candidate.startswith("*.") and hostname.endswith(candidate[1:]) and hostname != candidate[2:]


def _is_expected_hostname(hostname: str, settings: Settings, request_host: str | None) -> bool:
    normalized = (hostname or "").strip().lower()
    if not normalized:
        return False

    exact_hosts = {
        host
        for host in (
            _url_hostname(settings.auth_frontend_url),
            _url_hostname(settings.auth_public_base_url),
        )
        if host
    }
    patterns = [pattern.strip().lower() for pattern in settings.trusted_hosts if pattern and pattern.strip()]
    if settings.app.environment == "development":
        exact_hosts.update({"localhost", "127.0.0.1", "testserver"})

    frontend_host = _url_hostname(settings.auth_frontend_url)
    if request_host and frontend_host and request_host == frontend_host:
        return normalized == frontend_host

    if normalized in exact_hosts:
        return True
    if any(_matches_host_pattern(normalized, pattern) for pattern in patterns):
        return True
    if request_host and normalized == request_host and (
        request_host in exact_hosts or any(_matches_host_pattern(request_host, p) for p in patterns)
    ):
        return True
    return False


def _parse_challenge_ts(raw_ts: object) -> float | None:
    if not isinstance(raw_ts, str):
        return None
    text = raw_ts.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _claim_token_once(token_hash: str, now: float) -> bool:
    """Atomically claim a Turnstile token digest to block concurrent and sequential replays."""
    expires_at = now + TURNSTILE_REPLAY_RETENTION_SECONDS
    with transaction() as conn:
        conn.execute("DELETE FROM turnstile_used_tokens WHERE expires_at <= ?", (now,))
        try:
            conn.execute(
                "INSERT INTO turnstile_used_tokens (token_hash, expires_at) VALUES (?, ?)",
                (token_hash, expires_at),
            )
        except sqlite3.IntegrityError:
            return False
    return True


def _release_token_claim(token_hash: str) -> None:
    with transaction() as conn:
        conn.execute("DELETE FROM turnstile_used_tokens WHERE token_hash = ?", (token_hash,))


async def verify_turnstile(token: str, *, action: str, request: Request) -> None:
    """Verify a Cloudflare Turnstile token when enabled; fail closed on missing config or invalid tokens."""
    settings = get_settings()
    if not settings.turnstile_enabled:
        return

    if not settings.turnstile_site_key or not settings.turnstile_secret_key:
        logger.error("Turnstile is enabled but TURNSTILE_SITE_KEY or TURNSTILE_SECRET_KEY is missing.")
        raise HTTPException(status_code=503, detail="Bot verification is temporarily unavailable.")

    cleaned = (token or "").strip()
    if not cleaned or len(cleaned) > 2048:
        raise HTTPException(status_code=400, detail="Please complete the verification challenge.")

    token_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    now = time.time()
    if not _claim_token_once(token_hash, now):
        raise HTTPException(status_code=400, detail="Verification challenge expired or already used. Please try again.")

    remote_ip = resolve_client_ip(
        request.client.host if request.client else None,
        request.headers,
        settings.trusted_proxies,
    )
    payload: dict[str, str] = {
        "secret": settings.turnstile_secret_key,
        "response": cleaned,
        "idempotency_key": str(uuid.uuid4()),
    }
    if remote_ip and remote_ip != "unknown":
        payload["remoteip"] = remote_ip

    try:
        async with httpx.AsyncClient(timeout=TURNSTILE_TIMEOUT_SECONDS, follow_redirects=False) as client:
            upstream = await client.post(TURNSTILE_SITEVERIFY_URL, data=payload)
    except httpx.HTTPError as exc:
        _release_token_claim(token_hash)
        logger.warning("Turnstile siteverify request failed: %s", exc.__class__.__name__)
        raise HTTPException(status_code=503, detail="Verification service is temporarily unavailable. Please try again.") from exc

    if upstream.status_code >= 500:
        _release_token_claim(token_hash)
        logger.warning("Turnstile siteverify returned HTTP %s", upstream.status_code)
        raise HTTPException(status_code=503, detail="Verification service is temporarily unavailable. Please try again.")

    if upstream.status_code != 200:
        raise HTTPException(status_code=400, detail="Verification challenge failed. Please try again.")

    try:
        result = upstream.json()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Verification service returned an invalid response.") from exc

    if not isinstance(result, dict) or result.get("success") is not True:
        raise HTTPException(status_code=400, detail="Verification challenge failed. Please try again.")

    returned_action = str(result.get("action") or "").strip()
    if returned_action != action:
        raise HTTPException(status_code=400, detail="Verification challenge action mismatch. Please try again.")

    request_host = extract_host_header(request.headers.get("host"))
    if not _is_expected_hostname(str(result.get("hostname") or ""), settings, request_host):
        raise HTTPException(status_code=400, detail="Verification challenge hostname mismatch. Please try again.")

    challenge_ts = _parse_challenge_ts(result.get("challenge_ts"))
    verify_now = time.time()
    if (
        challenge_ts is None
        or (verify_now - challenge_ts) > TURNSTILE_TOKEN_TTL_SECONDS
        or (challenge_ts - verify_now) > TURNSTILE_CLOCK_SKEW_SECONDS
    ):
        raise HTTPException(status_code=400, detail="Verification challenge has expired. Please try again.")
