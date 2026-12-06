"""End-to-end tests for automated payOS VietQR billing, webhooks, reconciliation, Early Access, and Admin finance."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient
from payos import AsyncPayOS
import pytest

from backend.app import credits, payments
from backend.app.core.config import get_settings
from backend.app.core.db import init_db, transaction
from backend.app.routes import accounts


TEST_CLIENT_ID = "test-payos-client-id"
TEST_API_KEY = "test-payos-api-key"
TEST_CHECKSUM_KEY = "test-payos-checksum-key-64-chars-minimum-for-hmac-sha256-signing"


def _sign_payos_data(data: dict, checksum_key: str = TEST_CHECKSUM_KEY) -> str:
    """Compute official payOS HMAC-SHA256 signature over sorted data key=value pairs."""
    sorted_keys = sorted(data.keys())
    parts = []
    for k in sorted_keys:
        v = data[k]
        if v is None:
            v = ""
        elif isinstance(v, (dict, list)):
            v = json.dumps(v, separators=(",", ":"), ensure_ascii=False)
        parts.append(f"{k}={v}")
    query_str = "&".join(parts)
    return hmac.new(checksum_key.encode("utf-8"), query_str.encode("utf-8"), hashlib.sha256).hexdigest()


class FakePayOSClient:
    """Drop-in mock for AsyncPayOS using real payOS HMAC webhook verification."""

    def __init__(self):
        self._real = AsyncPayOS(
            client_id=TEST_CLIENT_ID,
            api_key=TEST_API_KEY,
            checksum_key=TEST_CHECKSUM_KEY,
        )
        self.links_by_order: dict[int, dict] = {}
        self.cancelled_orders: list[int] = []
        self.confirmed_webhooks: list[str] = []
        self.payment_requests = SimpleNamespace(
            create=self._create,
            get=self._get,
            cancel=self._cancel,
        )
        self.webhooks = SimpleNamespace(
            verify=self._real.webhooks.verify,
            confirm=self._confirm,
        )

    async def _create(self, payment_data):
        order_code = int(payment_data.order_code)
        link_id = f"plink_{order_code}"
        record = {
            "bin": "970422",
            "account_number": "0123456789",
            "account_name": "SEMAGIST DEMO",
            "amount": int(payment_data.amount),
            "amount_paid": 0,
            "amount_remaining": int(payment_data.amount),
            "description": payment_data.description,
            "order_code": order_code,
            "currency": "VND",
            "payment_link_id": link_id,
            "id": link_id,
            "status": "PENDING",
            "expired_at": payment_data.expired_at,
            "checkout_url": f"https://pay.payos.vn/web/{link_id}",
            "qr_code": f"00020101021238570010A000000727012700069704220113{order_code}",
            "transactions": [],
        }
        self.links_by_order[order_code] = record
        return SimpleNamespace(**record)

    async def _get(self, order_code: int):
        rec = self.links_by_order.get(int(order_code))
        if not rec:
            raise ValueError(f"Unknown order {order_code}")
        return SimpleNamespace(**rec)

    async def _cancel(self, order_code: int, cancellation_reason: str | None = None):
        self.cancelled_orders.append(int(order_code))
        rec = self.links_by_order[int(order_code)]
        rec["status"] = "CANCELLED"
        return SimpleNamespace(**rec)

    async def _confirm(self, webhook_url: str):
        self.confirmed_webhooks.append(webhook_url)
        return SimpleNamespace(webhook_url=webhook_url, account_name="SEMAGIST", account_number="0123456789")

    async def aclose(self):
        await self._real.aclose()


@pytest.fixture
def payment_env(monkeypatch):
    monkeypatch.setenv("PAYMENT_PROVIDER", "payos")
    monkeypatch.setenv("PAYMENT_ENABLED", "true")
    monkeypatch.setenv("PAYOS_CLIENT_ID", TEST_CLIENT_ID)
    monkeypatch.setenv("PAYOS_API_KEY", TEST_API_KEY)
    monkeypatch.setenv("PAYOS_CHECKSUM_KEY", TEST_CHECKSUM_KEY)
    monkeypatch.setenv("PAYMENT_EXPIRATION_MINUTES", "15")
    monkeypatch.setenv("PAYMENT_CURRENCY", "VND")
    monkeypatch.setenv("USD_TO_VND_RATE", "25400")
    monkeypatch.setenv("APP_ENVIRONMENT", "development")
    get_settings.cache_clear()
    fake = FakePayOSClient()
    monkeypatch.setattr(payments, "create_payos_client", lambda: fake)
    init_db()
    yield fake
    get_settings.cache_clear()


def _create_verified_user(email: str, *, role: str = "user") -> tuple[str, str]:
    account_id = "acct_" + hashlib.sha256(email.encode()).hexdigest()[:16]
    with transaction() as conn:
        conn.execute(
            "INSERT INTO accounts(account_id,email,password_hash,full_name,phone,research_interests,verified,created_at) VALUES(?,?,?,?,?,?,1,?)",
            (account_id, email, "hash", "Test Researcher", "", "AI", time.time()),
        )
        accounts.ensure_governance(conn, account_id, role=role, is_active=1)
        from backend.app.entitlements import prepare_signup, claim_welcome
        prepare_signup(conn, account_id, email)
        claim_welcome(conn, account_id)
        token = accounts.issue_session(conn, account_id)
    return account_id, token


def _make_signed_webhook_payload(
    order_code: int,
    amount: int,
    payment_link_id: str,
    *,
    currency: str = "VND",
    code: str = "00",
    reference: str = "FT2633600001",
    checksum_key: str = TEST_CHECKSUM_KEY,
) -> dict:
    data = {
        "orderCode": order_code,
        "amount": amount,
        "description": f"Semagist {str(order_code)[-6:]}",
        "accountNumber": "0123456789",
        "reference": reference,
        "transactionDateTime": "2026-12-02 14:45:00",
        "currency": currency,
        "paymentLinkId": payment_link_id,
        "code": code,
        "desc": "success" if code == "00" else "failed",
        "counterAccountBankId": "",
        "counterAccountBankName": "",
        "counterAccountName": "",
        "counterAccountNumber": "",
        "virtualAccountName": "",
        "virtualAccountNumber": "",
    }
    return {
        "code": code,
        "desc": "success" if code == "00" else "failed",
        "success": code == "00",
        "data": data,
        "signature": _sign_payos_data(data, checksum_key),
    }


def test_plans_defaults_welcome_and_early_access(payment_env):
    with TestClient(get_app()) as client:
        plans_res = client.get("/api/v1/credits/plans")
        assert plans_res.status_code == 200
        body = plans_res.json()
        assert body["payments_enabled"] is True
        assert body["auto_renew"] is False
        assert body["usd_to_vnd_rate"] == 25400.0
        by_id = {p["id"]: p for p in body["plans"]}
        assert by_id["free"]["price_vnd"] == 0
        assert by_id["free"]["credits"] == 500
        assert by_id["free"]["tokens_5h"] == 200_000
        assert by_id["free"]["tokens_7d"] == 1_000_000
        assert by_id["pro"]["price_vnd"] == 50_000
        assert by_id["pro"]["credits"] == 5_000
        assert by_id["pro"]["tokens_5h"] == 1_000_000
        assert by_id["pro"]["tokens_7d"] == 10_000_000
        assert by_id["max"]["price_vnd"] == 100_000
        assert by_id["max"]["credits"] == 15_000
        assert by_id["max"]["tokens_5h"] == 3_000_000
        assert by_id["max"]["tokens_7d"] == 30_000_000

        # Verified user receives 500 welcome Credits and can stack Early Access (2,000 Credits) once
        _, user_tok = _create_verified_user("researcher@example.edu")
        headers = {"Authorization": f"Bearer {user_tok}"}
        wallet = client.get("/api/v1/credits", headers=headers).json()
        assert wallet["available_credits"] == 500

        redeem_ok = client.post(
            "/api/v1/credits/redeem",
            headers=headers,
            json={"code": "EARLYACCESS", "idempotency_key": "early-redeem-1"},
        )
        assert redeem_ok.status_code == 200
        assert redeem_ok.json()["credits"] == 2000

        wallet_after = client.get("/api/v1/credits", headers=headers).json()
        assert wallet_after["available_credits"] == 2500

        # Repeated Early Access claim is rejected
        redeem_dup = client.post(
            "/api/v1/credits/redeem",
            headers=headers,
            json={"code": "EARLYACCESS", "idempotency_key": "early-redeem-2"},
        )
        assert redeem_dup.status_code == 409


def get_app():
    from backend.app.main import app
    return app


def test_full_payos_vietqr_flow_idempotency_renewals_and_upgrade_rules(payment_env):
    fake_payos = payment_env
    uid, user_tok = _create_verified_user("buyer@example.edu")
    headers = {"Authorization": f"Bearer {user_tok}"}

    with TestClient(get_app()) as client:
        # Custom top-up or free plan cannot be purchased via checkout
        assert client.post(
            "/api/v1/payments/orders",
            headers=headers,
            json={"plan_id": "topup", "idempotency_key": "bad-topup-123"},
        ).status_code == 422

        # Create Research Pro order
        res1 = client.post(
            "/api/v1/payments/orders",
            headers=headers,
            json={"plan_id": "pro", "idempotency_key": "order-pro-key-1"},
        )
        assert res1.status_code == 200
        order1 = res1.json()["order"]
        assert order1["status"] == "pending"
        assert order1["amount_vnd"] == 50_000
        assert order1["credits_to_grant"] == 5_000
        assert order1["qr_code"].startswith("000201")

        # Idempotent retry returns exact same order
        res1_dup = client.post(
            "/api/v1/payments/orders",
            headers=headers,
            json={"plan_id": "pro", "idempotency_key": "order-pro-key-1"},
        )
        assert res1_dup.status_code == 200
        assert res1_dup.json()["order"]["order_id"] == order1["order_id"]

        # Reusing same idempotency_key for a different plan returns 409
        assert client.post(
            "/api/v1/payments/orders",
            headers=headers,
            json={"plan_id": "max", "idempotency_key": "order-pro-key-1"},
        ).status_code == 409

        # Frontend return URL verification BEFORE webhook NEVER grants credits
        before_poll = client.get(
            f"/api/v1/payments/orders/by-code/{order1['order_code']}?sync=true",
            headers=headers,
        )
        assert before_poll.status_code == 200
        assert before_poll.json()["order"]["status"] == "pending"
        assert client.get("/api/v1/credits", headers=headers).json()["available_credits"] == 500

        # Invalid webhook signature is rejected and grants 0 credits
        bad_webhook = _make_signed_webhook_payload(
            order1["order_code"], 50_000, order1["payment_link_id"], checksum_key="wrong-key"
        )
        assert client.post("/api/v1/payments/payos/webhook", json=bad_webhook).status_code == 400
        assert client.get("/api/v1/credits", headers=headers).json()["available_credits"] == 500

        # Valid signed webhook activates Pro and grants 5,000 Credits (500 welcome + 5000 = 5500)
        good_webhook = _make_signed_webhook_payload(
            order1["order_code"], 50_000, order1["payment_link_id"]
        )
        wh_res = client.post("/api/v1/payments/payos/webhook", json=good_webhook)
        assert wh_res.status_code == 200
        assert wh_res.json()["status"] == "processed"

        wallet_after_pro = client.get("/api/v1/credits", headers=headers).json()
        assert wallet_after_pro["available_credits"] == 5500
        assert wallet_after_pro["plan"]["plan"] == "pro"
        pro_exp_1 = wallet_after_pro["plan"]["expires_at"]
        assert 29 * 86400 < pro_exp_1 - time.time() <= 30 * 86400 + 5

        # Duplicate webhook is idempotent and never double-grants
        wh_dup = client.post("/api/v1/payments/payos/webhook", json=good_webhook)
        assert wh_dup.status_code == 200
        assert wh_dup.json()["status"] == "duplicate"
        assert client.get("/api/v1/credits", headers=headers).json()["available_credits"] == 5500

        # Active Pro blocks re-subscribing to Pro and requires contacting admin to upgrade to Max
        res2 = client.post(
            "/api/v1/payments/orders",
            headers=headers,
            json={"plan_id": "pro", "idempotency_key": "order-pro-key-2"},
        )
        assert res2.status_code == 409

        res_upgrade_blocked = client.post(
            "/api/v1/payments/orders",
            headers=headers,
            json={"plan_id": "max", "idempotency_key": "order-max-blocked-2"},
        )
        assert res_upgrade_blocked.status_code == 409
        assert "discord" in res_upgrade_blocked.json()["detail"].lower()

        # Fresh user activates Max directly and sync-via-payOS settles once; further self-serve buys are locked
        _, max_tok = _create_verified_user("maxbuyer@example.edu")
        max_headers = {"Authorization": f"Bearer {max_tok}"}
        res3 = client.post(
            "/api/v1/payments/orders",
            headers=max_headers,
            json={"plan_id": "max", "idempotency_key": "order-max-key-3"},
        )
        order3 = res3.json()["order"]
        assert order3["amount_vnd"] == 100_000
        # Test sync-via-payOS fallback path (simulating payOS PAID before webhook)
        fake_payos.links_by_order[order3["order_code"]]["status"] = "PAID"
        fake_payos.links_by_order[order3["order_code"]]["amount_paid"] = 100_000
        fake_payos.links_by_order[order3["order_code"]]["transactions"] = [
            SimpleNamespace(reference="FT3", transaction_date_time="2026-12-02 14:50:00")
        ]
        synced = client.get(f"/api/v1/payments/orders/{order3['order_id']}?sync=true", headers=max_headers).json()["order"]
        assert synced["status"] == "paid"

        wallet_max = client.get("/api/v1/credits", headers=max_headers).json()
        assert wallet_max["available_credits"] == 15_500
        assert wallet_max["plan"]["plan"] == "max"
        assert 29 * 86400 < wallet_max["plan"]["expires_at"] - time.time() <= 30 * 86400 + 5

        # Max -> Pro downgrade and Max -> Max duplicate purchase are blocked while Max is active
        downgrade = client.post(
            "/api/v1/payments/orders",
            headers=max_headers,
            json={"plan_id": "pro", "idempotency_key": "order-downgrade-4"},
        )
        assert downgrade.status_code == 409
        repeat_max = client.post(
            "/api/v1/payments/orders",
            headers=max_headers,
            json={"plan_id": "max", "idempotency_key": "order-max-repeat-4"},
        )
        assert repeat_max.status_code == 409

        # Concurrent duplicate webhook deliveries must still only grant once
        _, conc_tok = _create_verified_user("concbuyer@example.edu")
        conc_headers = {"Authorization": f"Bearer {conc_tok}"}
        res4 = client.post(
            "/api/v1/payments/orders",
            headers=conc_headers,
            json={"plan_id": "max", "idempotency_key": "order-max-conc-5"},
        )
        order4 = res4.json()["order"]
        wh4 = _make_signed_webhook_payload(order4["order_code"], 100_000, order4["payment_link_id"], reference="FT_CONC")
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(
                pool.map(
                    lambda _: client.post("/api/v1/payments/payos/webhook", json=wh4).json()["status"],
                    range(4),
                )
            )
        assert statuses.count("processed") == 1
        assert statuses.count("duplicate") == 3
        assert client.get("/api/v1/credits", headers=conc_headers).json()["available_credits"] == 15_500


def test_webhook_edge_cases_amount_mismatch_late_payment_and_admin_reconciliation(payment_env):
    _, user_tok = _create_verified_user("edge@example.edu")
    _, admin_tok = _create_verified_user("admin@example.edu", role="admin")
    u_headers = {"Authorization": f"Bearer {user_tok}"}
    a_headers = {"Authorization": f"Bearer {admin_tok}"}

    with TestClient(get_app()) as client:
        # 1. Amount mismatch
        o_bad_amt = client.post(
            "/api/v1/payments/orders",
            headers=u_headers,
            json={"plan_id": "pro", "idempotency_key": "edge-amt-1"},
        ).json()["order"]
        wh_underpaid = _make_signed_webhook_payload(
            o_bad_amt["order_code"], 49_000, o_bad_amt["payment_link_id"], reference="FT_UNDER"
        )
        res_under = client.post("/api/v1/payments/payos/webhook", json=wh_underpaid).json()
        assert res_under["status"] == "rejected_amount"
        assert client.get("/api/v1/credits", headers=u_headers).json()["available_credits"] == 500

        # 2. Payment link ID mismatch
        o_link = client.post(
            "/api/v1/payments/orders",
            headers=u_headers,
            json={"plan_id": "pro", "idempotency_key": "edge-link-2"},
        ).json()["order"]
        wh_link = _make_signed_webhook_payload(
            o_link["order_code"], 50_000, "wrong_link_id", reference="FT_LINK"
        )
        assert client.post("/api/v1/payments/payos/webhook", json=wh_link).json()["status"] == "rejected_payment_link_mismatch"
        assert client.get("/api/v1/credits", headers=u_headers).json()["available_credits"] == 500

        # 3. Currency mismatch
        wh_curr = _make_signed_webhook_payload(
            o_link["order_code"], 50_000, o_link["payment_link_id"], currency="USD", reference="FT_CURR"
        )
        assert client.post("/api/v1/payments/payos/webhook", json=wh_curr).json()["status"] == "rejected_currency"

        # 4. Expired order + late payment -> held for admin review -> admin reconciles
        with transaction() as conn:
            conn.execute("UPDATE payment_orders SET expires_at=? WHERE order_id=?", (time.time() - 60, o_link["order_id"]))
        wh_late = _make_signed_webhook_payload(
            o_link["order_code"], 50_000, o_link["payment_link_id"], reference="FT_LATE"
        )
        res_late = client.post("/api/v1/payments/payos/webhook", json=wh_late).json()
        assert res_late["status"] == "late_payment_review"
        assert client.get("/api/v1/credits", headers=u_headers).json()["available_credits"] == 500

        # Admin reconciles late payment
        rec_res = client.post(
            f"/api/v1/admin/payments/orders/{o_link['order_id']}/reconcile",
            headers=a_headers,
            json={"action": "fulfill", "paid_amount_vnd": 50_000, "reason": "Confirmed bank settlement"},
        )
        assert rec_res.status_code == 200
        assert rec_res.json()["order"]["status"] == "paid"
        assert client.get("/api/v1/credits", headers=u_headers).json()["available_credits"] == 5500

        # Webhook logs & payOS status never expose secret credentials
        wh_logs = client.get("/api/v1/admin/payments/webhooks", headers=a_headers).json()["items"]
        assert len(wh_logs) >= 4
        status_json = client.get("/api/v1/admin/payments/status", headers=a_headers).json()
        serialized = json.dumps(status_json)
        assert TEST_API_KEY not in serialized
        assert TEST_CHECKSUM_KEY not in serialized
        assert TEST_CLIENT_ID not in serialized


def test_admin_manual_adjustments_batch_promos_finance_and_prod_gating(payment_env, monkeypatch):
    uid, user_tok = _create_verified_user("adj@example.edu")
    _, admin_tok = _create_verified_user("adm@example.edu", role="admin")
    u_headers = {"Authorization": f"Bearer {user_tok}"}
    a_headers = {"Authorization": f"Bearer {admin_tok}"}

    with TestClient(get_app()) as client:
        # Grant Pro via webhook first (500 welcome + 5000 pro = 5500)
        order = client.post(
            "/api/v1/payments/orders",
            headers=u_headers,
            json={"plan_id": "pro", "idempotency_key": "adj-pro-1"},
        ).json()["order"]
        wh = _make_signed_webhook_payload(order["order_code"], 50_000, order["payment_link_id"])
        assert client.post("/api/v1/payments/payos/webhook", json=wh).status_code == 200

        # Positive manual adjustment
        adj_pos = client.post(
            f"/api/v1/admin/credits/users/{uid}/adjust",
            headers=a_headers,
            json={
                "amount_credits": 1000,
                "kind": "adjustment",
                "reason": "Goodwill compensation",
                "days": 30,
                "revenue_vnd_delta": 0,
                "idempotency_key": "adj-pos-key-1",
            },
        )
        assert adj_pos.status_code == 200
        assert adj_pos.json()["after_available_credits"] == 6500

        # Negative deduction exceeding balance is blocked (no negative balance)
        adj_too_much = client.post(
            f"/api/v1/admin/credits/users/{uid}/adjust",
            headers=a_headers,
            json={
                "amount_credits": -99999,
                "kind": "revocation",
                "reason": "Invalid excessive deduction",
                "revenue_vnd_delta": 0,
                "idempotency_key": "adj-neg-fail-1",
            },
        )
        assert adj_too_much.status_code == 409

        # Valid refund deduction + plan revocation
        adj_refund = client.post(
            f"/api/v1/admin/credits/users/{uid}/adjust",
            headers=a_headers,
            json={
                "amount_credits": -5000,
                "kind": "refund",
                "reason": "Customer requested refund within 24h",
                "revenue_vnd_delta": -50000,
                "order_id": order["order_id"],
                "revoke_plan": True,
                "idempotency_key": "adj-neg-ok-1",
            },
        )
        assert adj_refund.status_code == 200
        assert adj_refund.json()["after_available_credits"] == 1500
        assert client.get("/api/v1/credits", headers=u_headers).json()["plan"]["plan"] == "free"

        # Batch promo code generation
        batch_res = client.post(
            "/api/v1/admin/credits/campaigns/batch",
            headers=a_headers,
            json={
                "name_prefix": "VIP Early",
                "code_prefix": "VIP-",
                "count": 3,
                "reward_credits": 2000,
                "credit_lifetime_days": 30,
                "max_redemptions": 1,
                "stacking_group": "early_access",
                "stackable": True,
            },
        )
        assert batch_res.status_code == 200
        assert batch_res.json()["count"] == 3
        vip_code = batch_res.json()["items"][0]["code"]
        assert client.post(
            "/api/v1/credits/redeem",
            headers=u_headers,
            json={"code": vip_code, "idempotency_key": "redeem-vip-1"},
        ).status_code == 200

        # Finance metrics check (1000 Credits = $1, 4x markup, 25400 VND/USD -> 6350 VND/1k Credits)
        fin = client.get("/api/v1/admin/operations/finance", headers=a_headers).json()
        assert fin["usd_to_vnd_rate"] == 25400.0
        assert fin["pricing_multiplier"] == 4.0
        assert fin["estimated_api_cost_vnd_per_1k_credits"] == 6350
        assert fin["payos_revenue_vnd"] == 50_000
        assert fin["refunds_vnd"] == 50_000
        assert fin["revenue_vnd"] == 0
        # 1500 (user remaining) + 2000 (VIP promo) + 500 (admin's welcome lot) = 4000
        assert fin["outstanding_credits"] == 4000.0

        # Production gating: localhost URLs cannot activate live payments in production
        monkeypatch.setenv("APP_ENVIRONMENT", "production")
        monkeypatch.setenv("AUTH_REQUIRED", "true")
        monkeypatch.setenv("AUTH_PUBLIC_BASE_URL", "https://api.semagist.example")
        monkeypatch.setenv("AUTH_FRONTEND_URL", "https://semagist.example")
        monkeypatch.setenv("AUTH_REDIRECT_URIS", "https://semagist.example/")
        monkeypatch.setenv("PAYMENT_RETURN_URL", "http://localhost:5173/payment/success")
        monkeypatch.setenv("PAYMENT_CANCEL_URL", "http://localhost:5173/payment/cancel")
        get_settings.cache_clear()
        assert payments.is_payments_active() is False

        monkeypatch.setenv("PAYMENT_RETURN_URL", "https://semagist.example/payment/success")
        monkeypatch.setenv("PAYMENT_CANCEL_URL", "https://semagist.example/payment/cancel")
        get_settings.cache_clear()
        assert payments.is_payments_active() is True
