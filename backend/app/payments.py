"""Automated payOS VietQR payment service, webhook verification, and reconciliation."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import logging
import secrets
import time
from typing import Any, AsyncGenerator, Dict, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import HTTPException
from payos import AsyncPayOS, PayOSError, WebhookError
from payos.types import CreatePaymentLinkRequest, ItemData

from backend.app import entitlements
from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.cache.runtime import DerivedCache, singleflight
from backend.app.credits import grant_credits, is_admin_owner

logger = logging.getLogger(__name__)


def _is_public_https(url: str) -> bool:
    parsed = urlsplit((url or "").strip())
    host = (parsed.hostname or "").lower()
    return (
        parsed.scheme == "https"
        and bool(host)
        and not parsed.username and not parsed.password and not parsed.fragment
        and not any(ord(c) <= 32 for c in url)
        and host not in ("localhost", "127.0.0.1", "0.0.0.0", "::1")
    )


def payment_gateway_status(conn=None) -> Dict[str, Any]:
    """Return non-secret payment gateway readiness and configuration status."""
    settings = get_settings()
    provider = settings.payment_provider or "payos"
    client_ok = bool(settings.payos_client_id)
    api_key_ok = bool(settings.payos_api_key)
    checksum_ok = bool(settings.payos_checksum_key)
    credentials_configured = client_ok and api_key_ok and checksum_ok

    webhook_path = "/api/v1/payments/payos/webhook"
    public_base = settings.auth_public_base_url.rstrip("/")
    webhook_url = f"{public_base}{webhook_path}"
    frontend_base = settings.auth_frontend_url.rstrip("/")
    return_url = settings.payment_return_url or f"{frontend_base}/payment/success"
    cancel_url = settings.payment_cancel_url or f"{frontend_base}/payment/cancel"

    env = settings.app.environment
    is_prod = env != "development"
    https_webhook_ready = _is_public_https(webhook_url)
    https_returns_ready = _is_public_https(return_url) and _is_public_https(cancel_url)

    payments_enabled = bool(
        settings.payment_enabled
        and provider == "payos"
        and credentials_configured
        and (not is_prod or (https_webhook_ready and https_returns_ready))
    )

    db = conn or get_connection()
    counts_row = db.execute(
        """
        SELECT
            COUNT(*) AS total_orders,
            COALESCE(SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END), 0) AS pending_orders,
            COALESCE(SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END), 0) AS paid_orders,
            COALESCE(SUM(CASE WHEN status IN ('amount_mismatch','late_payment') THEN 1 ELSE 0 END), 0) AS review_orders,
            COALESCE(SUM(CASE WHEN status='paid' THEN paid_amount_vnd ELSE 0 END), 0) AS paid_revenue_vnd
        FROM payment_orders
        """
    ).fetchone()
    last_webhook = db.execute(
        "SELECT received_at, processing_status, signature_valid FROM payment_webhook_logs ORDER BY received_at DESC LIMIT 1"
    ).fetchone()

    warnings_list = []
    if not settings.payment_enabled:
        warnings_list.append("PAYMENT_ENABLED is false in .env.")
    if not credentials_configured:
        warnings_list.append("Missing PAYOS_CLIENT_ID, PAYOS_API_KEY, or PAYOS_CHECKSUM_KEY.")
    if not https_webhook_ready:
        warnings_list.append("AUTH_PUBLIC_BASE_URL is not a public HTTPS URL; payOS webhooks require a public HTTPS endpoint (e.g. Cloudflare Tunnel).")
    if is_prod and not https_returns_ready:
        warnings_list.append("Production mode requires HTTPS PAYMENT_RETURN_URL and PAYMENT_CANCEL_URL.")

    return {
        "provider": provider,
        "environment": env,
        "payment_flag_enabled": bool(settings.payment_enabled),
        "payments_enabled": payments_enabled,
        "credentials_configured": credentials_configured,
        "client_id_configured": client_ok,
        "api_key_configured": api_key_ok,
        "checksum_key_configured": checksum_ok,
        "expiration_minutes": int(settings.payment_expiration_minutes),
        "currency": settings.payment_currency or "VND",
        "webhook_path": webhook_path,
        "webhook_url": webhook_url,
        "return_url": return_url,
        "cancel_url": cancel_url,
        "https_webhook_ready": https_webhook_ready,
        "https_returns_ready": https_returns_ready,
        "warnings": warnings_list,
        "orders_summary": dict(counts_row) if counts_row else {},
        "last_webhook": dict(last_webhook) if last_webhook else None,
    }


def is_payments_active() -> bool:
    settings = get_settings()
    if not (
        settings.payment_enabled
        and (settings.payment_provider or "payos") == "payos"
        and settings.payos_client_id
        and settings.payos_api_key
        and settings.payos_checksum_key
    ):
        return False
    if settings.app.environment != "development":
        webhook_url = f"{settings.auth_public_base_url.rstrip('/')}/api/v1/payments/payos/webhook"
        frontend_base = settings.auth_frontend_url.rstrip("/")
        return_url = settings.payment_return_url or f"{frontend_base}/payment/success"
        cancel_url = settings.payment_cancel_url or f"{frontend_base}/payment/cancel"
        if not (_is_public_https(webhook_url) and _is_public_https(return_url) and _is_public_https(cancel_url)):
            return False
    return True


def create_payos_client() -> AsyncPayOS:
    """Create a configured AsyncPayOS client from backend .env settings."""
    settings = get_settings()
    if not (settings.payos_client_id and settings.payos_api_key and settings.payos_checksum_key):
        raise HTTPException(503, "payOS payment gateway credentials are not configured.")
    return AsyncPayOS(
        client_id=settings.payos_client_id,
        api_key=settings.payos_api_key,
        checksum_key=settings.payos_checksum_key,
        timeout=20.0,
        max_retries=2,
    )


@asynccontextmanager
async def payos_client_context() -> AsyncGenerator[Any, None]:
    client = create_payos_client()
    try:
        yield client
    finally:
        aclose = getattr(client, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:
                pass


def _append_query(url: str, **params: Any) -> str:
    parsed = urlsplit(url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    for k, v in params.items():
        if v is not None:
            query[k] = str(v)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment))


def _serialize_order(row, *, include_qr: bool = True) -> Dict[str, Any]:
    data = dict(row)
    if not include_qr:
        data.pop("qr_code", None)
    return data


def _generate_order_code(conn) -> int:
    # Positive integer <= JS MAX_SAFE_INTEGER (9,007,199,254,740,991)
    for _ in range(16):
        candidate = int(time.time() * 1000) * 1000 + secrets.randbelow(1000)
        if candidate <= 0:
            continue
        if not conn.execute("SELECT 1 FROM payment_orders WHERE order_code=?", (candidate,)).fetchone():
            return candidate
    raise HTTPException(500, "Unable to allocate unique payment order code.")


def _expire_stale_pending_orders(conn, owner_id: Optional[str] = None, now: Optional[float] = None) -> None:
    ts = time.time() if now is None else now
    if owner_id:
        conn.execute(
            "UPDATE payment_orders SET status='expired', provider_status='EXPIRED', updated_at=? WHERE owner_id=? AND status='pending' AND expires_at<=?",
            (ts, owner_id, ts),
        )
    else:
        conn.execute(
            "UPDATE payment_orders SET status='expired', provider_status='EXPIRED', updated_at=? WHERE status='pending' AND expires_at<=?",
            (ts, ts),
        )


def fulfill_order_in_tx(
    conn,
    order_id: str,
    *,
    amount_vnd: int,
    currency: str = "VND",
    reference: str = "",
    tx_datetime: str = "",
    now: Optional[float] = None,
    allow_late_or_mismatch: bool = False,
    actor_id: Optional[str] = None,
    reason: Optional[str] = None,
) -> tuple[Dict[str, Any], str]:
    """Atomically validate and fulfill a paid order inside an open BEGIN IMMEDIATE transaction."""
    ts = time.time() if now is None else now
    order = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
    if not order:
        raise HTTPException(404, "Payment order not found.")

    if order["status"] == "paid" and order["fulfilled_at"] is not None:
        return _serialize_order(order), "duplicate"

    if not allow_late_or_mismatch:
        if (currency or "VND").upper() != str(order["currency"] or "VND").upper():
            conn.execute(
                "UPDATE payment_orders SET failure_reason=?, updated_at=? WHERE order_id=?",
                (f"Currency mismatch: expected {order['currency']}, received {currency}", ts, order_id),
            )
            updated = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
            return _serialize_order(updated), "rejected_currency"

        if int(amount_vnd) != int(order["amount_vnd"]):
            conn.execute(
                """UPDATE payment_orders
                   SET status='amount_mismatch', paid_amount_vnd=?, provider_reference=?,
                       transaction_datetime=?, failure_reason=?, paid_at=COALESCE(paid_at, ?), updated_at=?
                   WHERE order_id=?""",
                (
                    int(amount_vnd),
                    reference,
                    tx_datetime,
                    f"Amount mismatch: expected {order['amount_vnd']} VND, received {amount_vnd} VND",
                    ts,
                    ts,
                    order_id,
                ),
            )
            updated = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
            return _serialize_order(updated), "rejected_amount"

        if order["status"] in ("expired", "cancelled", "failed") or ts > float(order["expires_at"]):
            conn.execute(
                """UPDATE payment_orders
                   SET status='late_payment', paid_amount_vnd=?, provider_status='PAID',
                       provider_reference=?, transaction_datetime=?,
                       failure_reason=?, paid_at=COALESCE(paid_at, ?), updated_at=?
                   WHERE order_id=?""",
                (
                    int(amount_vnd),
                    reference,
                    tx_datetime,
                    "Payment received after order expiration or cancellation; awaiting admin reconciliation.",
                    ts,
                    ts,
                    order_id,
                ),
            )
            updated = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
            return _serialize_order(updated), "late_payment_review"

    plan_id = order["plan_id"]
    owner_id = order["owner_id"]
    existing_plan = conn.execute("SELECT plan, expires_at FROM account_plans WHERE owner_id=?", (owner_id,)).fetchone()

    if (
        not allow_late_or_mismatch
        and plan_id == "pro"
        and existing_plan
        and existing_plan["plan"] == "max"
        and existing_plan["expires_at"]
        and float(existing_plan["expires_at"]) > ts
    ):
        conn.execute(
            """UPDATE payment_orders
               SET status='late_payment', paid_amount_vnd=?, provider_status='PAID',
                   provider_reference=?, transaction_datetime=?,
                   failure_reason=?, paid_at=COALESCE(paid_at, ?), updated_at=?
               WHERE order_id=?""",
            (
                int(amount_vnd),
                reference,
                tx_datetime,
                "Active Research Max plan prevented automatic downgrade to Research Pro; awaiting admin reconciliation.",
                ts,
                ts,
                order_id,
            ),
        )
        updated = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
        return _serialize_order(updated), "late_payment_review"

    duration_days = int(order["duration_days"])
    if (
        existing_plan
        and existing_plan["plan"] == plan_id
        and existing_plan["expires_at"]
        and float(existing_plan["expires_at"]) > ts
    ):
        plan_expires_at = float(existing_plan["expires_at"]) + duration_days * 86400
    else:
        plan_expires_at = ts + duration_days * 86400

    # Purchased Credit lots always expire 30 days (duration_days) after issuance, independently of plan renewals.
    lot_expires_at = ts + duration_days * 86400

    conn.execute(
        """INSERT INTO account_plans(owner_id, plan, expires_at, updated_at)
           VALUES(?, ?, ?, ?)
           ON CONFLICT(owner_id) DO UPDATE SET
               plan=excluded.plan,
               expires_at=excluded.expires_at,
               updated_at=excluded.updated_at""",
        (owner_id, plan_id, plan_expires_at, ts),
    )

    lot = grant_credits(
        owner_id,
        int(order["credits_to_grant"]),
        plan_id,
        f"payos:order:{order['order_code']}",
        expires_at=lot_expires_at,
        revenue_vnd=int(amount_vnd),
        conn=conn,
    )

    conn.execute(
        """UPDATE payment_orders
           SET status='paid', paid_amount_vnd=?, provider_status='PAID',
               provider_reference=?, transaction_datetime=?,
               granted_lot_id=?, plan_expires_at=?, lot_expires_at=?,
               failure_reason='', paid_at=COALESCE(paid_at, ?), fulfilled_at=?, updated_at=?
           WHERE order_id=?""",
        (
            int(amount_vnd),
            reference,
            tx_datetime,
            lot["lot_id"],
            plan_expires_at,
            lot_expires_at,
            ts,
            ts,
            ts,
            order_id,
        ),
    )
    updated = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
    if actor_id:
        entitlements.audit(
            conn,
            actor_id,
            "reconcile_payment_order",
            order_id,
            {
                "order_code": order["order_code"],
                "owner_id": owner_id,
                "plan_id": plan_id,
                "amount_vnd": int(amount_vnd),
                "credits_granted": int(order["credits_to_grant"]),
                "lot_id": lot["lot_id"],
                "reason": reason or "Admin payment reconciliation",
            },
        )
    return _serialize_order(updated), "processed"


async def create_plan_order(owner_id: str, plan_id: str, idempotency_key: str) -> Dict[str, Any]:
    """Create or return an idempotent payOS VietQR payment order for Pro or Max."""
    if not is_payments_active():
        raise HTTPException(503, "Automated VietQR payments are currently unavailable.")
    if plan_id not in ("pro", "max"):
        raise HTTPException(422, "Only Research Pro and Research Max plans can be purchased.")

    settings = get_settings()
    now = time.time()

    with transaction() as conn:
        _expire_stale_pending_orders(conn, owner_id=owner_id, now=now)

        prior = conn.execute(
            "SELECT * FROM payment_orders WHERE owner_id=? AND idempotency_key=?",
            (owner_id, idempotency_key),
        ).fetchone()
        if prior:
            if prior["plan_id"] != plan_id:
                raise HTTPException(409, "This checkout request identifier was already used for a different plan.")
            return _serialize_order(prior)

        # Reserve before awaiting payOS. Concurrent clicks and uncertain provider
        # responses must never allocate a second external payment link.
        creating = conn.execute(
            "SELECT * FROM payment_orders WHERE owner_id=? AND status='processing' ORDER BY created_at DESC LIMIT 1",
            (owner_id,),
        ).fetchone()
        if creating:
            if creating['plan_id'] != plan_id:
                raise HTTPException(409, "A checkout is being reconciled. Please retry later.")
            return _serialize_order(creating)
        if conn.execute("SELECT COUNT(*) FROM payment_orders WHERE owner_id=? AND created_at>?", (owner_id, now - 3600)).fetchone()[0] >= 10:
            raise HTTPException(429, "Too many checkout attempts. Please retry later.", headers={'Retry-After': '3600'})

        account = conn.execute(
            "SELECT account_id, email, full_name, verified FROM accounts WHERE account_id=?",
            (owner_id,),
        ).fetchone()
        if not account or not account["verified"]:
            raise HTTPException(403, "Verify your account before purchasing a plan.")
        if is_admin_owner(owner_id, conn):
            raise HTTPException(409, "Administrator accounts already have Ultimate unlimited access.")

        active_plan = conn.execute(
            "SELECT plan, expires_at FROM account_plans WHERE owner_id=?",
            (owner_id,),
        ).fetchone()
        if active_plan and active_plan["expires_at"] and float(active_plan["expires_at"]) > now:
            cur_plan = str(active_plan["plan"] or "").lower()
            exp_iso = datetime.fromtimestamp(float(active_plan["expires_at"]), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if cur_plan == "max":
                raise HTTPException(
                    409,
                    f"You already have an active Research Max plan (expires {exp_iso}). Please contact an administrator for plan assistance.",
                )
            if cur_plan == "pro":
                if plan_id == "pro":
                    raise HTTPException(
                        409,
                        f"You already have an active Research Pro plan (expires {exp_iso}) and cannot re-subscribe to Pro.",
                    )
                if plan_id == "max":
                    raise HTTPException(
                        409,
                        "To upgrade from Research Pro to Research Max, please contact an administrator via Discord or Zalo.",
                    )

        cfg = entitlements.settings(conn)
        amount_vnd = int(cfg["max_price_vnd"] if plan_id == "max" else cfg["pro_price_vnd"])
        credits_to_grant = int(cfg["max_credits"] if plan_id == "max" else cfg["pro_credits"])
        duration_days = int(cfg["max_days"] if plan_id == "max" else cfg["pro_days"])
        if amount_vnd <= 0:
            raise HTTPException(422, "Configured plan price must be positive for online checkout.")

        reusable = conn.execute(
            """SELECT * FROM payment_orders
               WHERE owner_id=? AND plan_id=? AND amount_vnd=? AND status='pending' AND expires_at > ?
               ORDER BY created_at DESC LIMIT 1""",
            (owner_id, plan_id, amount_vnd, now + 120),
        ).fetchone()
        if reusable:
            return _serialize_order(reusable)

        order_code = _generate_order_code(conn)
        order_id = "ord_" + secrets.token_hex(12)
        expires_at = now + int(settings.payment_expiration_minutes) * 60
        plan_title = "Research Max" if plan_id == "max" else "Research Pro"
        description = f"Semagist {plan_id.upper()} {str(order_code)[-6:]}"
        frontend_base = settings.auth_frontend_url.rstrip("/")
        base_return = settings.payment_return_url or f"{frontend_base}/payment/success"
        base_cancel = settings.payment_cancel_url or f"{frontend_base}/payment/cancel"
        return_url = _append_query(base_return, orderId=order_id, orderCode=order_code)
        cancel_url = _append_query(base_cancel, orderId=order_id, orderCode=order_code)
        currency = settings.payment_currency or "VND"
        buyer_email = account["email"]
        buyer_name = account["full_name"] or None
        conn.execute(
            """INSERT INTO payment_orders(order_id,order_code,owner_id,item_type,plan_id,amount_vnd,
                currency,credits_to_grant,duration_days,description,status,provider_status,
                idempotency_key,created_at,updated_at,expires_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,'processing','CREATING',?,?,?,?)""",
            (order_id, order_code, owner_id, plan_id, plan_id, amount_vnd, currency,
             credits_to_grant, duration_days, description, idempotency_key, now, now, expires_at),
        )

    req = CreatePaymentLinkRequest(
        order_code=order_code,
        amount=amount_vnd,
        description=description,
        return_url=return_url,
        cancel_url=cancel_url,
        items=[ItemData(name=f"Semagist {plan_title} ({duration_days}d)", quantity=1, price=amount_vnd)],
        buyer_name=buyer_name,
        buyer_email=buyer_email,
        expired_at=int(expires_at),
    )

    try:
        async with payos_client_context() as client:
            link_resp = await client.payment_requests.create(payment_data=req)
    except PayOSError as exc:
        logger.warning("payOS create payment link uncertain for order %s (error_type=%s)", order_code, type(exc).__name__)
        raise HTTPException(502, "Unable to create VietQR payment link with payOS. Please retry.") from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("payOS create payment link uncertain for order %s (error_type=%s)", order_code, type(exc).__name__)
        raise HTTPException(502, "Unable to contact payOS payment gateway.") from exc

    created_ts = time.time()
    created_link_id = getattr(link_resp, "payment_link_id", None) or ""
    checkout_url = getattr(link_resp, "checkout_url", "") or ""
    qr_code = getattr(link_resp, "qr_code", "") or ""
    bin_code = getattr(link_resp, "bin", "") or ""
    account_number = getattr(link_resp, "account_number", "") or ""
    account_name = getattr(link_resp, "account_name", "") or ""
    provider_status = str(getattr(link_resp, "status", "PENDING") or "PENDING")
    resp_expired_at = getattr(link_resp, "expired_at", None)
    effective_expires_at = float(resp_expired_at) if resp_expired_at else float(expires_at)

    with transaction() as conn:
        # A fast webhook may already have fulfilled this reserved order. Attach
        # provider metadata without reverting that terminal status or its credits.
        conn.execute(
            """UPDATE payment_orders SET payment_link_id=?,checkout_url=?,qr_code=?,bin=?,
               account_number=?,account_name=?,provider_status=?,updated_at=?,expires_at=?,
               status=CASE WHEN status='processing' THEN 'pending' ELSE status END
               WHERE order_id=?""",
            (created_link_id or None, checkout_url, qr_code, bin_code, account_number,
             account_name, provider_status, created_ts, effective_expires_at, order_id),
        )
        row = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
        return _serialize_order(row)


_sync_checks = DerivedCache('payos-sync-checks')
PAYOS_SYNC_COOLDOWN_SECONDS = 3


async def sync_order_with_payos(order_row: Dict[str, Any]) -> Dict[str, Any]:
    """Share concurrent polls; consult durable state even during the cooldown."""
    key = (get_settings().db_path, order_row['order_id'])
    async def refresh():
        row = get_connection().execute('SELECT * FROM payment_orders WHERE order_id=? AND owner_id=?',
                                       (order_row['order_id'], order_row['owner_id'])).fetchone()
        if not row:
            raise HTTPException(404, 'Payment order not found.')
        current = _serialize_order(row)
        if current['status'] in ('paid', 'amount_mismatch', 'late_payment'):
            return current
        last = _sync_checks.get(key)
        if last is not None and time.monotonic() - last < PAYOS_SYNC_COOLDOWN_SECONDS:
            return current
        try:
            return await _sync_order_with_payos(current)
        finally:
            _sync_checks[key] = time.monotonic()
    return await singleflight(('payos-sync', *key), refresh)


async def _sync_order_with_payos(order_row: Dict[str, Any]) -> Dict[str, Any]:
    """Query payOS server-to-server for an order's authoritative payment status."""
    order_id = order_row["order_id"]
    if order_row["status"] in ("paid", "amount_mismatch", "late_payment"):
        return order_row
    if not is_payments_active():
        if order_row["status"] == "pending" and time.time() > float(order_row["expires_at"]):
            with transaction() as conn:
                _expire_stale_pending_orders(conn, owner_id=order_row["owner_id"])
                fresh = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
                return _serialize_order(fresh) if fresh else order_row
        return order_row

    try:
        async with payos_client_context() as client:
            info = await client.payment_requests.get(int(order_row["order_code"]))
    except Exception as exc:
        logger.debug("payOS sync check deferred for order %s (error_type=%s)", order_row["order_code"], type(exc).__name__)
        if order_row["status"] == "pending" and time.time() > float(order_row["expires_at"]):
            with transaction() as conn:
                _expire_stale_pending_orders(conn, owner_id=order_row["owner_id"])
                fresh = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
                return _serialize_order(fresh) if fresh else order_row
        return order_row

    now = time.time()
    provider_status = str(getattr(info, "status", "") or "").upper()
    amount_paid = int(getattr(info, "amount_paid", 0) or 0)
    txs = getattr(info, "transactions", None) or []
    first_tx = txs[0] if txs else None
    reference = str(getattr(first_tx, "reference", "") or "") if first_tx else ""
    tx_datetime = str(getattr(first_tx, "transaction_date_time", "") or "") if first_tx else ""

    with transaction() as conn:
        current = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
        if not current:
            return order_row
        if current["status"] == "paid" and current["fulfilled_at"] is not None:
            return _serialize_order(current)

        if provider_status == "PAID" and amount_paid > 0:
            updated, _ = fulfill_order_in_tx(
                conn,
                order_id,
                amount_vnd=amount_paid,
                currency=str(current["currency"] or "VND"),
                reference=reference,
                tx_datetime=tx_datetime,
                now=now,
            )
            return updated

        if provider_status in ("CANCELLED", "EXPIRED") and current["status"] in ("pending", "processing"):
            next_status = "cancelled" if provider_status == "CANCELLED" else "expired"
            conn.execute(
                "UPDATE payment_orders SET status=?, provider_status=?, updated_at=? WHERE order_id=?",
                (next_status, provider_status, now, order_id),
            )
        elif current["status"] == "pending" and now > float(current["expires_at"]):
            conn.execute(
                "UPDATE payment_orders SET status='expired', provider_status='EXPIRED', updated_at=? WHERE order_id=?",
                (now, order_id),
            )
        elif provider_status and provider_status != current["provider_status"]:
            conn.execute(
                "UPDATE payment_orders SET provider_status=?, updated_at=? WHERE order_id=?",
                (provider_status, now, order_id),
            )
        fresh = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
        return _serialize_order(fresh) if fresh else order_row


async def cancel_plan_order(owner_id: str, order_id: str, reason: str = "Cancelled by user") -> Dict[str, Any]:
    """Cancel an unpaid pending order (first verifying with payOS it has not been paid)."""
    conn = get_connection()
    order = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
    if not order or order["owner_id"] != owner_id:
        raise HTTPException(404, "Payment order not found.")
    if order["status"] == "paid":
        raise HTTPException(409, "This payment order is already paid.")
    if order["status"] in ("cancelled", "expired"):
        return _serialize_order(order)

    # Check live status first so we never cancel an order the user just paid.
    synced = await sync_order_with_payos(_serialize_order(order))
    if synced["status"] == "paid":
        return synced

    if is_payments_active():
        try:
            async with payos_client_context() as client:
                await client.payment_requests.cancel(int(order["order_code"]), cancellation_reason=reason[:200])
        except PayOSError as exc:
            logger.warning("payOS cancel returned error for order %s (error_type=%s)", order["order_code"], type(exc).__name__)
            raise HTTPException(502, 'Payment cancellation could not be confirmed. Please retry later.') from exc

    now = time.time()
    with transaction() as db:
        current = db.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
        if current["status"] == "paid":
            return _serialize_order(current)
        db.execute(
            "UPDATE payment_orders SET status='cancelled', provider_status='CANCELLED', failure_reason=?, updated_at=? WHERE order_id=?",
            (reason[:300], now, order_id),
        )
        fresh = db.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
        return _serialize_order(fresh)


def _insert_webhook_log(
    conn,
    *,
    webhook_id: str,
    order_code: Optional[int],
    payment_link_id: str,
    signature_valid: bool,
    processing_status: str,
    http_status: int,
    code: str,
    desc: str,
    amount_vnd: Optional[int],
    currency: str,
    reference: str,
    raw_payload: str,
    error_message: str,
    received_at: float,
) -> None:
    conn.execute(
        """INSERT INTO payment_webhook_logs (
               webhook_id, provider, order_code, payment_link_id, event_type,
               signature_valid, processing_status, http_status, code, desc,
               amount_vnd, currency, reference, raw_payload_json, error_message,
               received_at, processed_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            webhook_id, "payos", order_code, payment_link_id, "payment_webhook",
            int(signature_valid), processing_status, http_status, code, desc,
            amount_vnd, currency, reference, raw_payload[:32768], error_message[:1000],
            received_at, time.time(),
        ),
    )


async def process_payos_webhook(raw_body: bytes) -> Dict[str, Any]:
    """Verify payOS HMAC signature, validate order & amount, and fulfill atomically."""
    received_at = time.time()
    if len(raw_body) > 65536:
        raise HTTPException(413, 'Webhook payload too large.')
    webhook_id = "wh_" + secrets.token_hex(12)
    raw_text = raw_body.decode("utf-8", errors="replace")

    try:
        parsed_body = json.loads(raw_text) if raw_text.strip() else {}
    except json.JSONDecodeError:
        raise HTTPException(400, "Invalid webhook JSON payload.")

    if not isinstance(parsed_body, dict):
        raise HTTPException(400, "Webhook payload must be a JSON object.")

    try:
        async with payos_client_context() as client:
            verified = await client.webhooks.verify(raw_body)
    except (WebhookError, ValueError) as exc:
        # Unauthenticated input must never allocate persistent rows or store raw data.
        raise HTTPException(400, "Invalid payOS webhook signature.") from exc

    order_code = int(verified.order_code)
    amount_vnd = int(verified.amount)
    currency = str(verified.currency or "VND").upper()
    payment_link_id = str(verified.payment_link_id or "")
    reference = str(verified.reference or "")
    tx_datetime = str(verified.transaction_date_time or "")
    top_code = str(parsed_body.get("code") or "")
    data_code = str(verified.code or "")
    success_flag = parsed_body.get("success", True)

    if top_code != "00" or data_code != "00" or success_flag is False:
        with transaction() as conn:
            _insert_webhook_log(
                conn,
                webhook_id=webhook_id, order_code=order_code, payment_link_id=payment_link_id,
                signature_valid=True, processing_status="ignored_non_success",
                http_status=200, code=data_code or top_code, desc=str(verified.desc or ""),
                amount_vnd=amount_vnd, currency=currency, reference=reference,
                raw_payload=raw_text, error_message="Non-success webhook status",
                received_at=received_at,
            )
        return {"success": True, "status": "ignored_non_success"}

    with transaction() as conn:
        order = conn.execute("SELECT * FROM payment_orders WHERE order_code=?", (order_code,)).fetchone()
        if not order:
            # payOS confirmWebhook sends a signed test payload (typically orderCode=123)
            status_label = "test_ping" if order_code == 123 else "rejected_not_found"
            _insert_webhook_log(
                conn,
                webhook_id=webhook_id, order_code=order_code, payment_link_id=payment_link_id,
                signature_valid=True, processing_status=status_label,
                http_status=200, code=data_code, desc=str(verified.desc or ""),
                amount_vnd=amount_vnd, currency=currency, reference=reference,
                raw_payload=raw_text,
                error_message="" if status_label == "test_ping" else "Matching order_code not found",
                received_at=received_at,
            )
            return {"success": True, "status": status_label}

        if order["payment_link_id"] and payment_link_id and order["payment_link_id"] != payment_link_id:
            _insert_webhook_log(
                conn,
                webhook_id=webhook_id, order_code=order_code, payment_link_id=payment_link_id,
                signature_valid=True, processing_status="rejected_payment_link_mismatch",
                http_status=200, code=data_code, desc=str(verified.desc or ""),
                amount_vnd=amount_vnd, currency=currency, reference=reference,
                raw_payload=raw_text,
                error_message=f"Expected payment_link_id {order['payment_link_id']}, got {payment_link_id}",
                received_at=received_at,
            )
            return {"success": True, "status": "rejected_payment_link_mismatch"}

        updated_order, result_status = fulfill_order_in_tx(
            conn,
            order["order_id"],
            amount_vnd=amount_vnd,
            currency=currency,
            reference=reference,
            tx_datetime=tx_datetime,
            now=received_at,
        )
        _insert_webhook_log(
            conn,
            webhook_id=webhook_id, order_code=order_code, payment_link_id=payment_link_id,
            signature_valid=True, processing_status=result_status,
            http_status=200, code=data_code, desc=str(verified.desc or ""),
            amount_vnd=amount_vnd, currency=currency, reference=reference,
            raw_payload=raw_text, error_message=updated_order.get("failure_reason", ""),
            received_at=received_at,
        )
        return {"success": True, "status": result_status, "order_id": updated_order["order_id"]}
