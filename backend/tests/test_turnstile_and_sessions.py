"""Regression tests for Cloudflare Turnstile verification, CSP, and session invalidation."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import transactional_email
from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.main import app
from backend.app.routes import accounts

PASSWORD = "valid research passphrase 2026"


def _seed_user(email: str = "turnstile@example.com", *, verified: int = 1):
    account_id = "acct_" + email.split("@")[0]
    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO accounts(
                account_id, email, password_hash, full_name, phone,
                personal_info, research_interests, verified, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                account_id,
                email,
                accounts.password_hash(PASSWORD),
                "Test Researcher",
                "",
                "",
                "ML",
                verified,
                time.time(),
            ),
        )
        token_a = accounts.issue_session(conn, account_id)
        token_b = accounts.issue_session(conn, account_id)
    return account_id, token_a, token_b


def _enable_turnstile(monkeypatch, *, site_key: str = "1x00000000000000000000AA", secret_key: str = "1x0000000000000000000000000000000AA"):
    settings = get_settings()
    monkeypatch.setattr(settings, "turnstile_enabled", True)
    monkeypatch.setattr(settings, "turnstile_site_key", site_key)
    monkeypatch.setattr(settings, "turnstile_secret_key", secret_key)
    return settings


def _mock_siteverify(monkeypatch, handler):
    orig_post = httpx.AsyncClient.post

    async def fake_post(self, url, data=None, **kwargs):
        if str(url) == "https://challenges.cloudflare.com/turnstile/v0/siteverify":
            return handler(url, data or {})
        return await orig_post(self, url, data=data, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)


def test_turnstile_public_config_never_exposes_secret(monkeypatch):
    with TestClient(app) as client:
        disabled = client.get("/api/v1/auth/turnstile")
        assert disabled.status_code == 200
        assert disabled.json() == {"enabled": False, "site_key": "", "configured": True}

        _enable_turnstile(monkeypatch, site_key="pub-key-123", secret_key="super-secret-xyz")
        enabled = client.get("/api/v1/auth/turnstile")
        assert enabled.status_code == 200
        body = enabled.json()
        assert body == {"enabled": True, "site_key": "pub-key-123", "configured": True}
        assert "super-secret-xyz" not in enabled.text

        _enable_turnstile(monkeypatch, site_key="pub-key-123", secret_key="")
        unconfigured = client.get("/api/v1/auth/turnstile")
        assert unconfigured.status_code == 200
        assert unconfigured.json() == {"enabled": True, "site_key": "", "configured": False}


def test_turnstile_fails_closed_when_enabled_without_keys(monkeypatch):
    _seed_user()
    _enable_turnstile(monkeypatch, site_key="", secret_key="")
    with TestClient(app) as client:
        for path, payload in (
            ("/api/v1/auth/login", {"email": "turnstile@example.com", "password": PASSWORD, "turnstile_token": "tok"}),
            ("/api/v1/auth/forgot-password", {"email": "turnstile@example.com", "turnstile_token": "tok"}),
            ("/api/v1/auth/resend-by-email", {"email": "turnstile@example.com", "turnstile_token": "tok"}),
            ("/api/v1/auth/resend", {"registration_id": "r" * 43, "turnstile_token": "tok"}),
            (
                "/api/v1/auth/register",
                {
                    "email": "new@example.com",
                    "full_name": "New Researcher",
                    "password": PASSWORD,
                    "turnstile_token": "tok",
                },
            ),
        ):
            res = client.post(path, json=payload)
            assert res.status_code == 503, f"Expected fail-closed 503 for {path}, got {res.status_code}"


def test_turnstile_validates_action_hostname_expiry_and_replay(monkeypatch):
    _seed_user()
    monkeypatch.setattr(transactional_email, "deliver_email", lambda *a, **kw: None)
    _enable_turnstile(monkeypatch)
    calls = []

    def ok_siteverify(url, data):
        calls.append(data)
        return httpx.Response(
            200,
            json={
                "success": True,
                "action": "login",
                "hostname": "testserver",
                "challenge_ts": datetime.now(timezone.utc).isoformat(),
            },
        )

    _mock_siteverify(monkeypatch, ok_siteverify)

    with TestClient(app) as client:
        # Missing token rejected locally without contacting Siteverify
        missing = client.post("/api/v1/auth/login", json={"email": "turnstile@example.com", "password": PASSWORD})
        assert missing.status_code == 400
        assert len(calls) == 0

        # Valid token succeeds
        ok = client.post(
            "/api/v1/auth/login",
            json={"email": "turnstile@example.com", "password": PASSWORD, "turnstile_token": "valid-token-1"},
        )
        assert ok.status_code == 200
        assert len(calls) == 1
        assert calls[0]["response"] == "valid-token-1"

        # Replay of the same token is blocked locally before reaching Siteverify
        replay = client.post(
            "/api/v1/auth/login",
            json={"email": "turnstile@example.com", "password": PASSWORD, "turnstile_token": "valid-token-1"},
        )
        assert replay.status_code == 400
        assert len(calls) == 1

        # Action mismatch rejected
        wrong_action = client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "turnstile@example.com", "turnstile_token": "login-scoped-token"},
        )
        assert wrong_action.status_code == 400

    # Hostname mismatch rejected
    def bad_host_siteverify(url, data):
        return httpx.Response(
            200,
            json={
                "success": True,
                "action": "login",
                "hostname": "attacker.example.org",
                "challenge_ts": datetime.now(timezone.utc).isoformat(),
            },
        )

    _mock_siteverify(monkeypatch, bad_host_siteverify)
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "turnstile@example.com", "password": PASSWORD, "turnstile_token": "bad-host-token"},
        )
        assert res.status_code == 400

    # Expired challenge timestamp rejected
    expired_ts = (datetime.now(timezone.utc) - timedelta(seconds=360)).isoformat()

    def expired_siteverify(url, data):
        return httpx.Response(
            200,
            json={
                "success": True,
                "action": "login",
                "hostname": "testserver",
                "challenge_ts": expired_ts,
            },
        )

    _mock_siteverify(monkeypatch, expired_siteverify)
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "turnstile@example.com", "password": PASSWORD, "turnstile_token": "expired-token"},
        )
        assert res.status_code == 400

    # Upstream transport outage fails closed with 503
    async def error_post(self, url, data=None, **kwargs):
        raise httpx.ConnectError("cloudflare unreachable")

    monkeypatch.setattr(httpx.AsyncClient, "post", error_post)
    with TestClient(app) as client:
        outage = client.post(
            "/api/v1/auth/login",
            json={"email": "turnstile@example.com", "password": PASSWORD, "turnstile_token": "retryable-token"},
        )
        assert outage.status_code == 503


def test_turnstile_blocks_concurrent_replay_and_protects_all_endpoints(monkeypatch):
    _seed_user(email="verified@example.com", verified=1)
    monkeypatch.setattr(transactional_email, "deliver_email", lambda *a, **kw: None)
    _enable_turnstile(monkeypatch)
    seen_actions = []

    def action_echo_siteverify(url, data):
        token = data.get("response", "")
        action_name = token.split(":", 1)[0]
        seen_actions.append(action_name)
        return httpx.Response(
            200,
            json={
                "success": True,
                "action": action_name,
                "hostname": "testserver",
                "challenge_ts": datetime.now(timezone.utc).isoformat(),
            },
        )

    _mock_siteverify(monkeypatch, action_echo_siteverify)

    async def exercise_concurrent_and_routes():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            reg = await ac.post(
                "/api/v1/auth/register",
                json={
                    "email": "brandnew@example.com",
                    "full_name": "Brand New",
                    "password": PASSWORD,
                    "turnstile_token": "register:tok-1",
                },
            )
            assert reg.status_code == 200
            pending_id = reg.json()["registration_id"]

            r1, r2 = await asyncio.gather(
                ac.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": "verified@example.com", "turnstile_token": "forgot_password:race-1"},
                ),
                ac.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": "verified@example.com", "turnstile_token": "forgot_password:race-1"},
                ),
            )
            statuses = sorted([r1.status_code, r2.status_code])
            assert statuses == [200, 400]

            with transaction() as conn:
                conn.execute("UPDATE email_verifications SET sent_at = 0")

            resend_id = await ac.post(
                "/api/v1/auth/resend",
                json={"registration_id": pending_id, "turnstile_token": "resend_otp:tok-2"},
            )
            assert resend_id.status_code == 200

            with transaction() as conn:
                conn.execute("UPDATE email_verifications SET sent_at = 0")
                conn.execute("DELETE FROM auth_throttle")

            resend_email = await ac.post(
                "/api/v1/auth/resend-by-email",
                json={"email": "brandnew@example.com", "turnstile_token": "resend_otp:tok-3"},
            )
            assert resend_email.status_code == 200

    asyncio.run(exercise_concurrent_and_routes())
    assert seen_actions == ["register", "forgot_password", "resend_otp", "resend_otp"]


def test_oauth_and_rate_limit_and_csp_and_device_isolated_signout(monkeypatch):
    _, session_tab_device_a, session_device_b = _seed_user(email="isolation@example.com")
    _enable_turnstile(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, "google_client_id", "google-client-id")
    monkeypatch.setattr(settings, "google_client_secret", "google-client-secret")

    with TestClient(app) as client:
        # CSP includes Cloudflare Turnstile challenge origin
        root_res = client.get("/api/v1/auth/providers")
        assert root_res.status_code == 200
        assert root_res.json() == {"google": True, "github": False}
        csp = root_res.headers.get("content-security-policy-report-only", "")
        assert "https://challenges.cloudflare.com" in csp

        # OAuth start works normally without a Turnstile token
        oauth_start = client.post(
            "/api/v1/auth/google/start",
            headers={"Origin": "http://localhost:5173"},
            json={
                "redirect_uri": "http://localhost:5173/",
                "client_nonce": "nonce_" + "x" * 43,
                "intent": "login",
            },
        )
        assert oauth_start.status_code == 200
        assert "authorization_url" in oauth_start.json()

        # Rate limit still applies before Turnstile verification
        for _ in range(3):
            client.post("/api/v1/auth/forgot-password", json={"email": "isolation@example.com"})
        throttled = client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "isolation@example.com", "turnstile_token": "any-token"},
        )
        assert throttled.status_code == 429

        # Signout invalidates session A on backend without revoking device B's session
        signout_res = client.post(
            "/api/v1/auth/signout",
            headers={"Authorization": f"Bearer {session_tab_device_a}"},
        )
        assert signout_res.status_code == 200
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {session_tab_device_a}"}).status_code == 401
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {session_device_b}"}).status_code == 200
