"""Comprehensive tests for SMTP aliases, Super Admin bootstrap, RBAC, usage/cost tracking, pricing snapshots, budgets, and Admin API."""

import json
import pytest
from fastapi.testclient import TestClient

from backend.app.core.admin_bootstrap import bootstrap_super_admin
from backend.tests.conftest import TEST_ADMIN_EMAIL
from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.core.limits import check_budget_or_raise
from backend.app.main import app
from backend.app.providers.client import RetrievalClient, provider_tracking_scope
from backend.app.telemetry.usage import record_router_attempts, record_usage


def _extract_code(outbox_message) -> str:
    body = outbox_message.get_body(("plain",)).get_content()
    for token in body.split():
        if token.isdigit() and len(token) == 6:
            return token
    raise AssertionError(f"6-digit code not found in email: {body}")


def _make_verified_user(client: TestClient, mailbox, email: str, password: str = "ResearchUser!2026", full_name: str = "Test Researcher") -> tuple[str, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
            "research_interests": "Machine Learning",
        },
    )
    assert reg.status_code == 200, reg.text
    reg_id = reg.json()["registration_id"]
    code = _extract_code(mailbox[-1])
    ver = client.post("/api/v1/auth/verify", json={"registration_id": reg_id, "code": code})
    assert ver.status_code == 200, ver.text
    login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    data = login.json()
    return data["user"]["id"], data["token"]


@pytest.fixture()
def mailbox(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            pass

        def send_message(self, message, from_addr=None, to_addrs=None):
            sent.append(message)

    import smtplib
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_SECURE", "false")
    monkeypatch.setenv("SMTP_USER", "semagist.noreply@gmail.com")
    monkeypatch.setenv("SMTP_PASS", "app-pass-123456")
    monkeypatch.setenv("MAIL_FROM_NAME", "Semagist")
    monkeypatch.setenv("MAIL_FROM_EMAIL", "semagist.noreply@gmail.com")
    get_settings.cache_clear()
    return sent


def test_smtp_alias_resolution_from_dotenv_convention(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_SECURE", "false")
    monkeypatch.setenv("SMTP_USER", "semagist.noreply@gmail.com")
    monkeypatch.setenv("SMTP_PASS", "secret-app-password")
    monkeypatch.setenv("MAIL_FROM_NAME", "Semagist")
    monkeypatch.setenv("MAIL_FROM_EMAIL", "semagist.noreply@gmail.com")
    get_settings.cache_clear()

    s = get_settings()
    assert s.smtp_security == "starttls"
    assert s.smtp_username == "semagist.noreply@gmail.com"
    assert s.smtp_password == "secret-app-password"
    assert s.smtp_from == "Semagist <semagist.noreply@gmail.com>"


def test_super_admin_bootstrap_argon2id_first_login_and_rbac(monkeypatch, mailbox):
    with pytest.raises(RuntimeError):
        bootstrap_super_admin(require_env=True)

    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "SuperAdminInit!2026")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    get_settings.cache_clear()

    first = bootstrap_super_admin()
    assert first["status"] == "created"
    assert first["email"] == TEST_ADMIN_EMAIL
    assert first["role"] == "super_admin"
    assert first["must_change_password"] is True

    # Verify Argon2id password hash in DB, never plaintext
    row = get_connection().execute("SELECT account_id, password_hash FROM accounts WHERE email=?", (TEST_ADMIN_EMAIL,)).fetchone()
    assert row["password_hash"].startswith("$argon2id$")

    # Idempotent re-run preserves existing password hash
    second = bootstrap_super_admin()
    assert second["status"] == "already_exists"
    row2 = get_connection().execute("SELECT password_hash FROM accounts WHERE email=?", (TEST_ADMIN_EMAIL,)).fetchone()
    assert row2["password_hash"] == row["password_hash"]

    client = TestClient(app)

    # First login flags must_change_password and blocks workspace/admin access until rotated
    login = client.post(
        "/api/v1/auth/login",
        json={"email": TEST_ADMIN_EMAIL, "password": "SuperAdminInit!2026"},
    )
    assert login.status_code == 200, login.text
    admin_token = login.json()["token"]
    assert login.json()["user"]["role"] == "super_admin"
    assert login.json()["user"]["must_change_password"] is True

    # Allowed on /me, blocked on /admin/overview and /papers
    me_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {admin_token}"})
    assert me_res.status_code == 200
    assert me_res.json()["must_change_password"] is True

    blocked_admin = client.get("/api/v1/admin/overview", headers={"Authorization": f"Bearer {admin_token}"})
    assert blocked_admin.status_code == 403
    blocked_catalog = client.get("/api/v1/catalog/fields", headers={"Authorization": f"Bearer {admin_token}"})
    assert blocked_catalog.status_code == 403

    # Rotate password on first login
    changed = client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"current_password": "SuperAdminInit!2026", "password": "RotatedSuperAdmin!999"},
    )
    assert changed.status_code == 200, changed.text
    rotated_token = changed.json()["token"]
    assert changed.json()["user"]["must_change_password"] is False

    # Old token invalidated; new token accesses /admin/overview
    assert client.get("/api/v1/admin/overview", headers={"Authorization": f"Bearer {admin_token}"}).status_code == 401
    ok_admin = client.get("/api/v1/admin/overview", headers={"Authorization": f"Bearer {rotated_token}"})
    assert ok_admin.status_code == 200, ok_admin.text

    # Regular user cannot access /admin endpoints
    user_id, user_token = _make_verified_user(client, mailbox, "researcher@example.com")
    for method_name, path, kwargs in (
        ("get", "/api/v1/admin/overview", {}),
        ("get", "/api/v1/admin/users", {}),
        ("patch", f"/api/v1/admin/users/{user_id}/status", {"json": {"is_active": False}}),
        ("patch", f"/api/v1/admin/users/{user_id}/role", {"json": {"role": "admin"}}),
        ("put", "/api/v1/admin/budget", {"json": {"usd_to_vnd_rate": 25400, "daily_budget_usd": 10}}),
    ):
        res = getattr(client, method_name)(path, headers={"Authorization": f"Bearer {user_token}"}, **kwargs)
        assert res.status_code == 403, f"Expected 403 for regular user on {path}, got {res.status_code}"

    # Super Admin promotes user -> admin; regular admin still cannot assign roles (require_super_admin)
    promo = client.patch(
        f"/api/v1/admin/users/{user_id}/role",
        headers={"Authorization": f"Bearer {rotated_token}"},
        json={"role": "admin"},
    )
    assert promo.status_code == 200
    assert promo.json()["role"] == "admin"

    admin_denied_role = client.patch(
        f"/api/v1/admin/users/{first['account_id']}/role",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"role": "user"},
    )
    assert admin_denied_role.status_code == 403

    # Self-suspend & self-demote blocked
    assert client.patch(
        f"/api/v1/admin/users/{first['account_id']}/status",
        headers={"Authorization": f"Bearer {rotated_token}"},
        json={"is_active": False},
    ).status_code == 400
    assert client.patch(
        f"/api/v1/admin/users/{first['account_id']}/role",
        headers={"Authorization": f"Bearer {rotated_token}"},
        json={"role": "user"},
    ).status_code == 400


def test_user_suspension_session_revocation_and_unverified_resend(monkeypatch, mailbox):
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "SuperAdminInit!2026")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    get_settings.cache_clear()
    bootstrap_super_admin()
    client = TestClient(app)

    admin_login = client.post("/api/v1/auth/login", json={"email": TEST_ADMIN_EMAIL, "password": "SuperAdminInit!2026"}).json()
    rotated = client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {admin_login['token']}"},
        json={"current_password": "SuperAdminInit!2026", "password": "RotatedSuperAdmin!999"},
    ).json()["token"]

    # Register unverified user, test resend-by-email after clearing challenge sent_at window
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "pending@example.com",
            "password": "PendingPassword!2026",
            "full_name": "Pending User",
            "research_interests": "Quantum Computing",
        },
    )
    assert reg.status_code == 200
    with transaction() as conn:
        conn.execute("UPDATE email_verifications SET sent_at = sent_at - 120")
        conn.execute("UPDATE auth_throttle SET started_at=started_at-120 WHERE bucket LIKE 'resend-email-cooldown:%'")

    resend = client.post("/api/v1/auth/resend-by-email", json={"email": "pending@example.com"})
    assert resend.status_code == 200
    new_reg_id = resend.json()["registration_id"]
    new_code = _extract_code(mailbox[-1])
    ver = client.post("/api/v1/auth/verify", json={"registration_id": new_reg_id, "code": new_code})
    assert ver.status_code == 200

    # Log in as verified user
    user_login = client.post("/api/v1/auth/login", json={"email": "pending@example.com", "password": "PendingPassword!2026"}).json()
    uid, utok = user_login["user"]["id"], user_login["token"]
    assert client.get("/api/v1/catalog/fields", headers={"Authorization": f"Bearer {utok}"}).status_code == 200

    # Suspend account -> revokes existing session & blocks login
    susp = client.patch(
        f"/api/v1/admin/users/{uid}/status",
        headers={"Authorization": f"Bearer {rotated}"},
        json={"is_active": False, "reason": "Abuse test"},
    )
    assert susp.status_code == 200
    assert susp.json()["is_active"] is False
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {utok}"}).status_code == 401
    blocked_login = client.post("/api/v1/auth/login", json={"email": "pending@example.com", "password": "PendingPassword!2026"})
    assert blocked_login.status_code == 403

    # Reactivate -> login succeeds again
    react = client.patch(
        f"/api/v1/admin/users/{uid}/status",
        headers={"Authorization": f"Bearer {rotated}"},
        json={"is_active": True},
    )
    assert react.status_code == 200
    assert client.post("/api/v1/auth/login", json={"email": "pending@example.com", "password": "PendingPassword!2026"}).status_code == 200


@pytest.mark.asyncio
async def test_usage_cost_pricing_snapshots_idempotency_and_provider_tracking(monkeypatch, mailbox):
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "SuperAdminInit!2026")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("MOCK_PROVIDERS", "false")
    monkeypatch.setenv("API_KEY", "test-api-key")
    get_settings.cache_clear()
    bootstrap_super_admin()
    client = TestClient(app)

    admin_login = client.post("/api/v1/auth/login", json={"email": TEST_ADMIN_EMAIL, "password": "SuperAdminInit!2026"}).json()
    admin_token = client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {admin_login['token']}"},
        json={"current_password": "SuperAdminInit!2026", "password": "RotatedSuperAdmin!999"},
    ).json()["token"]
    uid, utok = _make_verified_user(client, mailbox, "usage@example.com")

    # 1. Verified chat-model pricing with cached tokens:
    # 800k uncached * $0.45/1M ($0.36) + 200k cached * $0.05/1M ($0.01) + 500k out * $3.20/1M ($1.60) = $1.97 USD = 50038 VND
    record_usage(
        owner_id=uid,
        operation="draft0",
        provider="default",
        model="chat-model",
        input_tokens=1_000_000,
        output_tokens=500_000,
        cached_tokens=200_000,
        reasoning_tokens=40_000,
        latency_ms=412.5,
        request_id="req-cost-1",
        idempotency_key="unique-step-1",
        auto_price=True,
    )
    # Duplicate idempotency_key must NOT double-count
    record_usage(
        owner_id=uid,
        operation="draft0",
        provider="default",
        model="chat-model",
        input_tokens=1_000_000,
        output_tokens=500_000,
        cached_tokens=200_000,
        request_id="req-cost-1",
        idempotency_key="unique-step-1",
        auto_price=True,
    )

    rows = get_connection().execute("SELECT * FROM usage_ledger WHERE owner_id=?", (uid,)).fetchall()
    assert len(rows) == 1
    assert rows[0]["provider"] == "default"
    assert abs(rows[0]["cost_usd"] - 1.97) < 1e-6
    assert abs(rows[0]["cost_vnd"] - 50038.0) < 0.01
    assert rows[0]["cost_is_estimated"] == 1
    assert rows[0]["usage_is_estimated"] == 0
    first_snapshot_id = rows[0]["pricing_snapshot_id"]

    # 2. Update pricing snapshot: historical row keeps old cost_usd & snapshot_id; new row uses new rate
    snap_res = client.post(
        "/api/v1/admin/pricing",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "provider": "default",
            "model": "chat-model",
            "input_usd_per_1m": 1.0,
            "output_usd_per_1m": 4.0,
            "cached_input_usd_per_1m": 0.1,
            "notes": "Updated test tariff",
        },
    )
    assert snap_res.status_code == 200
    record_usage(
        owner_id=uid,
        operation="audit0",
        provider="default",
        model="chat-model",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cached_tokens=0,
        idempotency_key="unique-step-2",
        auto_price=True,
    )
    rows_after = get_connection().execute("SELECT * FROM usage_ledger WHERE owner_id=? ORDER BY id ASC", (uid,)).fetchall()
    assert len(rows_after) == 2
    assert rows_after[0]["pricing_snapshot_id"] == first_snapshot_id
    assert abs(rows_after[0]["cost_usd"] - 1.97) < 1e-6
    assert rows_after[1]["pricing_snapshot_id"] != first_snapshot_id
    assert abs(rows_after[1]["cost_usd"] - 5.0) < 1e-6

    # 3. Embedding usage extraction from provider JSON
    from backend.app.credits import grant_credits, update_credit_settings
    grant_credits(uid, 5000, "topup", "test-embed-grant")
    update_credit_settings("admin", {
        "free_tokens_5h": 10_000_000,
        "free_tokens_7d": 10_000_000,
        "pro_tokens_5h": 20_000_000,
        "pro_tokens_7d": 20_000_000,
    })
    retrieval_client = RetrievalClient()

    class MockResponse:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload
            self.text = json.dumps(payload)

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    async def fake_post(client_self, url, **kwargs):
        return MockResponse({
            "data": [{"embedding": [0.01] * 1024, "index": 0}],
            "usage": {"prompt_tokens": 500, "total_tokens": 500},
        })

    import httpx
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    with provider_tracking_scope(owner_id=uid, request_id="req-embed-1"):
        vecs = await retrieval_client.get_embeddings(["passage: attention mechanisms"])
    assert len(vecs) == 1 and len(vecs[0]) == 1024

    embed_row = get_connection().execute("SELECT * FROM usage_ledger WHERE owner_id=? AND operation='embedding'", (uid,)).fetchone()
    assert embed_row is not None
    assert embed_row["input_tokens"] == 500
    assert embed_row["usage_is_estimated"] == 0
    assert abs(embed_row["cost_usd"] - (500 * 0.022 / 1_000_000.0)) < 1e-10

    # 4. Failed attempt recording (timeout)
    class FakeAttempt:
        model = "chat-model"
        returned_model = "chat-model"
        success = False
        usage_estimated = True
        input_tokens = 250
        output_tokens = 0
        cached_tokens = 0
        reasoning_tokens = 0
        latency_ms = 1234.0
        elapsed_seconds = 1.234
        error_type = "timeout"

    record_router_attempts(uid, "run-fail-1", "req-fail-1", "draft0", [FakeAttempt()])
    fail_row = get_connection().execute("SELECT * FROM usage_ledger WHERE request_id='req-fail-1'").fetchone()
    assert fail_row["status"] == "timeout"
    assert fail_row["error_type"] == "timeout"
    assert fail_row["latency_ms"] == 1234.0

    # 5. Per-user daily token/cost cap enforcement & global hard budget enforcement
    lim_res = client.put(
        f"/api/v1/admin/users/{uid}/limits",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"daily_token_limit": 1000, "daily_cost_limit_usd": 50.0},
    )
    assert lim_res.status_code == 200
    with pytest.raises(Exception) as exc_info:
        check_budget_or_raise(uid)
    assert exc_info.value.status_code == 429
    assert exc_info.value.detail["code"] == "USER_DAILY_TOKEN_LIMIT"

    # Raise user limit, set tight global budget -> verify global budget alert + 429
    client.put(
        f"/api/v1/admin/users/{uid}/limits",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"daily_token_limit": 999_999_999, "daily_cost_limit_usd": 999.0},
    )
    client.put(
        "/api/v1/admin/budget",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "usd_to_vnd_rate": 25400,
            "daily_budget_usd": 5.0,
            "monthly_budget_usd": 20.0,
            "alert_threshold_pct": 80.0,
            "enforce_hard_cap": True,
        },
    )
    with pytest.raises(Exception) as g_exc:
        check_budget_or_raise(uid)
    assert g_exc.value.status_code == 429
    assert g_exc.value.detail["code"] == "SYSTEM_DAILY_BUDGET_REACHED"

    # 6. Overview analytics & formula-safe CSV exports
    overview = client.get("/api/v1/admin/overview?range=7d", headers={"Authorization": f"Bearer {admin_token}"})
    assert overview.status_code == 200
    ov = overview.json()
    assert ov["users"]["total"] >= 2
    assert ov["tokens"]["total_cached_tokens"] == 200_000
    assert ov["tokens"]["failed_count"] == 1
    assert any(a["scope"] == "global_daily_budget" and a["severity"] == "critical" for a in ov["cost"]["alerts"])

    # Create user/request with '=' formula prefix to test CSV formula-injection escaping
    record_usage(owner_id=uid, operation="=SUM(A1:A2)", provider="default", model="chat-model", input_tokens=10, output_tokens=5, auto_price=True)
    csv_res = client.get("/api/v1/admin/export/requests.csv", headers={"Authorization": f"Bearer {admin_token}"})
    assert csv_res.status_code == 200
    assert "'=SUM(A1:A2)" in csv_res.text


@pytest.mark.asyncio
async def test_gateway_streaming_usage_and_unverified_oauth_cleanup(monkeypatch, mailbox):
    from backend.app.providers.client import LLMClient

    chunks_seen = []

    def respond(request):
        body = json.loads(request.content)
        assert body["stream"] is True
        sse = (
            'data: {"model":"chat-model","choices":[{"delta":{"content":"{\\"answer_blocks\\":[{\\"text\\":\\"Hi\\",\\"evidence_ids\\":[\\"p1\\"]}],\\"follow_ups\\":[]}"},"finish_reason":null}]}\n\n'
            'data: {"model":"chat-model","choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":120,"completion_tokens":15,"prompt_tokens_details":{"cached_tokens":40},"completion_tokens_details":{"reasoning_tokens":5}}}\n\n'
            'data: [DONE]\n\n'
        )
        return __import__("httpx").Response(200, headers={"content-type": "text/event-stream"}, text=sse)

    import httpx
    actual_client = httpx.AsyncClient
    monkeypatch.setattr(
        "backend.app.providers.client.httpx.AsyncClient",
        lambda **kw: actual_client(transport=httpx.MockTransport(respond), **kw),
    )
    gw = LLMClient(api_url="https://provider.test/v1", api_key="test-key")
    res = await gw.generate_step(
        "chat-model",
        [{"role": "user", "content": "[p1] Hello"}],
        mock=False,
        on_chunk=lambda _d, partial: chunks_seen.append(partial),
    )
    assert res["usage"] == {"input_tokens": 120, "output_tokens": 15}
    assert res["usage_estimated"] is False
    assert res["usage_details"]["cached_tokens"] == 40
    assert res["usage_details"]["reasoning_tokens"] == 5

    # Also test unverified OAuth placeholder gets cleaned up if email registration is completed
    import time
    with transaction() as conn:
        conn.execute(
            "INSERT INTO accounts (account_id, email, password_hash, full_name, phone, personal_info, research_interests, verified, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("acct_unver_oauth", "oauthconflict@example.com", "", "OAuth Draft", "", "", "", 0, time.time()),
        )
        conn.execute(
            "INSERT INTO identities (provider, subject, owner_id, display_name) VALUES (?,?,?,?)",
            ("github", "sub-999", "acct_unver_oauth", "OAuth Draft"),
        )
    client = TestClient(app)
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "oauthconflict@example.com",
            "password": "FreshPassword!2026",
            "full_name": "Real User",
            "research_interests": "Systems",
        },
    )
    assert reg.status_code == 200, reg.text
    leftover = get_connection().execute("SELECT * FROM identities WHERE owner_id='acct_unver_oauth'").fetchall()
    assert leftover == []
