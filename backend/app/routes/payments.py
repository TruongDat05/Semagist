"""FastAPI routes for payOS VietQR checkout, webhook verification, and admin payment operations."""
from __future__ import annotations

import time
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app import payments
from backend.app.core.db import get_connection, transaction
from backend.app.core.security import get_current_user, require_admin

router = APIRouter(tags=["payments"])


class StrictPaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class CreatePaymentOrderInput(StrictPaymentInput):
    plan_id: Literal["pro", "max"]
    idempotency_key: str = Field(min_length=8, max_length=128)


class ReconcileOrderInput(StrictPaymentInput):
    action: Literal["fulfill", "mark_cancelled", "mark_failed", "sync"] = "sync"
    paid_amount_vnd: Optional[int] = Field(default=None, gt=0, le=1_000_000_000)
    reason: str = Field(default="Admin payment reconciliation", min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Provide a reconciliation reason of at least 3 characters.")
        return cleaned


class ConfirmWebhookInput(StrictPaymentInput):
    webhook_url: Optional[str] = Field(default=None, max_length=512)


@router.get("/payments/config")
def get_payment_config():
    status = payments.payment_gateway_status()
    return {
        "provider": status["provider"],
        "payments_enabled": status["payments_enabled"],
        "currency": status["currency"],
        "expiration_minutes": status["expiration_minutes"],
    }


@router.post("/payments/orders")
async def create_order(body: CreatePaymentOrderInput, owner: str = Depends(get_current_user)):
    order = await payments.create_plan_order(owner, body.plan_id, body.idempotency_key)
    return {"order": order}


@router.get("/payments/orders")
def list_user_orders(
    limit: int = Query(default=25, ge=1, le=100),
    owner: str = Depends(get_current_user),
):
    with transaction() as conn:
        payments._expire_stale_pending_orders(conn, owner_id=owner)
        rows = conn.execute(
            "SELECT * FROM payment_orders WHERE owner_id=? ORDER BY created_at DESC LIMIT ?",
            (owner, limit),
        ).fetchall()
    return {"items": [payments._serialize_order(r, include_qr=r["status"] == "pending") for r in rows]}


@router.get("/payments/orders/by-code/{order_code}")
async def get_user_order_by_code(
    order_code: int,
    sync: bool = Query(default=True),
    owner: str = Depends(get_current_user),
):
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM payment_orders WHERE order_code=? AND owner_id=?",
        (order_code, owner),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Payment order not found.")
    order = payments._serialize_order(row)
    if sync and order["status"] in ("pending", "processing"):
        order = await payments.sync_order_with_payos(order)
    return {"order": order}


@router.get("/payments/orders/{order_id}")
async def get_user_order(
    order_id: str,
    sync: bool = Query(default=True),
    owner: str = Depends(get_current_user),
):
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM payment_orders WHERE order_id=? AND owner_id=?",
        (order_id, owner),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Payment order not found.")
    order = payments._serialize_order(row)
    if sync and order["status"] in ("pending", "processing"):
        order = await payments.sync_order_with_payos(order)
    return {"order": order}


@router.post("/payments/orders/{order_id}/cancel")
async def cancel_user_order(order_id: str, owner: str = Depends(get_current_user)):
    order = await payments.cancel_plan_order(owner, order_id)
    return {"order": order}


@router.post("/payments/payos/webhook")
async def payos_webhook(request: Request):
    from backend.app.routes.accounts import peer, throttle
    throttle('payos-webhook:' + peer(request), 600, 60)
    raw_body = await request.body()
    return await payments.process_payos_webhook(raw_body)


@router.get("/admin/payments/status")
def admin_payment_status(admin=Depends(require_admin)):
    return payments.payment_gateway_status()


@router.post("/admin/payments/confirm-webhook")
async def admin_confirm_webhook(body: ConfirmWebhookInput, admin=Depends(require_admin)):
    status = payments.payment_gateway_status()
    target_url = (body.webhook_url or status["webhook_url"]).strip()
    if target_url != status['webhook_url'] or not target_url.startswith("https://"):
        raise HTTPException(422, "Use the configured public HTTPS payOS webhook URL.")
    try:
        async with payments.payos_client_context() as client:
            resp = await client.webhooks.confirm(target_url)
    except Exception as exc:
        raise HTTPException(502, "payOS webhook confirmation failed. Check gateway configuration and retry.") from exc
    return {
        "webhook_url": target_url,
        "response": resp.model_dump() if hasattr(resp, "model_dump") else str(resp),
    }


@router.get("/admin/payments/orders")
def admin_list_orders(
    status: str = Query(default="all"),
    limit: int = Query(default=100, ge=1, le=500),
    admin=Depends(require_admin),
):
    with transaction() as conn:
        payments._expire_stale_pending_orders(conn)
        clauses = []
        params = []
        if status != "all":
            clauses.append("o.status = ?")
            params.append(status)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT o.*, a.email AS owner_email, a.full_name AS owner_name
            FROM payment_orders o
            LEFT JOIN accounts a ON a.account_id = o.owner_id
            {where_sql}
            ORDER BY o.created_at DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return {"items": [payments._serialize_order(r, include_qr=False) for r in rows]}


@router.get("/admin/payments/webhooks")
def admin_list_webhooks(
    limit: int = Query(default=100, ge=1, le=500),
    admin=Depends(require_admin),
):
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM payment_webhook_logs ORDER BY received_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    items = []
    for r in rows:
        item = dict(r)
        item["signature_valid"] = bool(item["signature_valid"])
        items.append(item)
    return {"items": items}


@router.post("/admin/payments/orders/{order_id}/reconcile")
async def admin_reconcile_order(
    order_id: str,
    body: ReconcileOrderInput,
    admin=Depends(require_admin),
):
    conn = get_connection()
    row = conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Payment order not found.")
    order = payments._serialize_order(row)

    if body.action == "sync":
        synced = await payments.sync_order_with_payos(order)
        return {"order": synced, "action": "sync"}

    now = time.time()
    with transaction() as db:
        current = db.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
        if not current:
            raise HTTPException(404, "Payment order not found.")
        if current["status"] == "paid" and current["fulfilled_at"] is not None:
            return {"order": payments._serialize_order(current), "action": "already_paid"}

        if body.action == "fulfill":
            amount_vnd = int(body.paid_amount_vnd or current["paid_amount_vnd"] or current["amount_vnd"])
            updated, status_label = payments.fulfill_order_in_tx(
                db,
                order_id,
                amount_vnd=amount_vnd,
                currency=str(current["currency"] or "VND"),
                reference=str(current["provider_reference"] or f"admin:{admin['account_id']}"),
                tx_datetime=str(current["transaction_datetime"] or ""),
                now=now,
                allow_late_or_mismatch=True,
                actor_id=admin["account_id"],
                reason=body.reason,
            )
            return {"order": updated, "action": status_label}

        next_status = "cancelled" if body.action == "mark_cancelled" else "failed"
        db.execute(
            "UPDATE payment_orders SET status=?, failure_reason=?, updated_at=? WHERE order_id=?",
            (next_status, body.reason, now, order_id),
        )
        from backend.app import entitlements
        entitlements.audit(
            db,
            admin["account_id"],
            "reconcile_payment_order_" + next_status,
            order_id,
            {"order_code": current["order_code"], "reason": body.reason},
        )
        fresh = db.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
        return {"order": payments._serialize_order(fresh), "action": next_status}
