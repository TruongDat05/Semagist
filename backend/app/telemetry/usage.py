"""Record operational metrics, provider-reported vs estimated tokens, latency, and costs.

Prevent double counting via optional idempotency keys, distinguish provider-reported
token counts from conservative estimates, and price AI usage against the
active pricing snapshot while preserving legacy rows untouched.
"""

from datetime import datetime, timezone
import sqlite3
import json
from urllib.parse import urlsplit
from typing import Any, Dict, List, Optional

from backend.app.core.db import get_connection, transaction
from backend.app.telemetry.pricing import compute_cost_for_usage

# Old migrations filled unknown estimates with zero. Interpret them without rewriting history.
KNOWN_COST_SQL = "CASE WHEN cost_is_estimated = 1 AND cost_usd = 0 AND pricing_snapshot_id IS NULL THEN NULL ELSE cost_usd END"


def configured_usage_models() -> dict[str, str]:
    """Map configured wire names and known aliases to one display name."""
    from backend.app.core.config import get_settings
    from backend.app.telemetry.pricing import DEFAULT_MODEL_PRICING

    settings = get_settings()
    models = [settings.models.generator, settings.models.vision, settings.retrieval.embedding_model, settings.retrieval.reranker_model]
    aliases = {}
    for model in filter(None, models):
        names = {model.lower()}
        for entry in DEFAULT_MODEL_PRICING:
            known = {entry["model"].lower(), *(alias.lower() for alias in entry["aliases"])}
            if model.lower() in known:
                names.update(known)
        aliases.update(dict.fromkeys(names, model))
    return aliases


def configured_usage_provider() -> str:
    from urllib.parse import urlsplit
    from backend.app.core.config import get_settings

    return "reference" if urlsplit(get_settings().api_url).hostname == "reference-provider.example.test" else "default"


def record_usage(
    owner_id: str,
    operation: str,
    provider: str,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: Optional[float] = None,
    status: str = "success",
    run_id: Optional[str] = None,
    *,
    request_id: Optional[str] = None,
    cached_tokens: int = 0,
    reasoning_tokens: int = 0,
    latency_ms: float = 0.0,
    usage_is_estimated: Optional[bool] = None,
    error_type: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    auto_price: bool = False,
    billing_attempt_id: Optional[str] = None,
    settlement_uncertain: bool = False,
    provider_endpoint: Optional[str] = None,
    returned_model: Optional[str] = None,
) -> None:
    """Record attempt usage and cost into SQLite usage_ledger idempotently."""
    input_tokens = max(0,int(input_tokens or 0))
    output_tokens = max(0,int(output_tokens or 0))
    cached_tokens = min(input_tokens,max(0,int(cached_tokens or 0)))
    reasoning_tokens = min(output_tokens,max(0,int(reasoning_tokens or 0)))
    now = datetime.now(timezone.utc).isoformat()
    norm_provider = (provider or "").strip().lower() or "unknown"
    is_est = bool(usage_is_estimated) if usage_is_estimated is not None else ("estimated" in str(status).lower())

    cost_vnd: Optional[float] = None
    usd_to_vnd_rate: Optional[float] = None
    snapshot_id: Optional[str] = None
    cost_is_estimated = 1 if cost_usd is None else 0

    with transaction() as conn:
        if cost_usd is None and auto_price:
            priced = compute_cost_for_usage(
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached_tokens,
                reasoning_tokens=reasoning_tokens,
                provider=norm_provider,
                conn=conn,
            )
            cost_usd = priced["cost_usd"]
            cost_vnd = priced["cost_vnd"]
            usd_to_vnd_rate = priced["usd_to_vnd_rate"]
            snapshot_id = priced["snapshot_id"]
            cost_is_estimated = 1 if priced["cost_is_estimated"] else 0
        elif cost_usd is not None:
            from backend.app.telemetry.pricing import get_billing_settings
            rate = float(get_billing_settings(conn)["usd_to_vnd_rate"])
            usd_to_vnd_rate = rate
            cost_vnd = round(float(cost_usd) * rate, 4)

        service_charge = credits_debited = None
        if billing_attempt_id:
            from backend.app.credits import hold_price, settle_hold
            hold = conn.execute('SELECT * FROM credit_holds WHERE hold_id=? AND owner_id=?',
                                (billing_attempt_id,owner_id)).fetchone()
            if not hold:
                raise ValueError('Usage references an unknown reservation')
            cost_usd, micro = hold_price(hold,input_tokens,output_tokens,cached_tokens,reasoning_tokens)
            usd_to_vnd_rate = json.loads(hold['pricing_json'])['usd_to_vnd_rate']
            cost_vnd = cost_usd * usd_to_vnd_rate
            snapshot_id = json.loads(hold['pricing_json'])['snapshot_id']
            cost_is_estimated = 1  # tariff-derived; not an upstream invoice
            if settlement_uncertain:
                conn.execute("UPDATE credit_holds SET status='uncertain' WHERE hold_id=? AND status IN ('reserved','dispatched')",(billing_attempt_id,))
            else:
                settled = settle_hold(billing_attempt_id,input_tokens,output_tokens,cached_tokens,reasoning_tokens,status,conn=conn)
                service_charge = settled['service_charge_usd']
                credits_debited = settled['charged_microrc'] / 1_000_000

        try:
            conn.execute(
                """
                INSERT INTO usage_ledger (
                    owner_id, run_id, request_id, operation, provider, model,
                    input_tokens, output_tokens, cached_tokens, reasoning_tokens,
                    latency_ms, cost_usd, cost_vnd, usd_to_vnd_rate, pricing_snapshot_id,
                    usage_is_estimated, cost_is_estimated, status, error_type, idempotency_key, created_at,
                    billing_attempt_id, service_charge_usd, credits_debited, admin_provider_identity, admin_returned_model
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    owner_id,
                    run_id,
                    request_id or run_id,
                    operation,
                    norm_provider,
                    model,
                    int(input_tokens or 0),
                    int(output_tokens or 0),
                    int(cached_tokens or 0),
                    int(reasoning_tokens or 0),
                    round(float(latency_ms or 0.0), 2),
                    cost_usd,
                    cost_vnd,
                    usd_to_vnd_rate,
                    snapshot_id,
                    1 if is_est else 0,
                    cost_is_estimated,
                    status,
                    error_type,
                    idempotency_key,
                    now, billing_attempt_id, service_charge, credits_debited,
                    ('reference' if provider_endpoint and urlsplit(provider_endpoint).hostname == 'reference-provider.example.test' else None),
                    returned_model,
                ),
            )
        except sqlite3.IntegrityError:
            # Only an actual duplicate attempt is idempotent; never conceal other constraints.
            if not ((idempotency_key and conn.execute('SELECT 1 FROM usage_ledger WHERE idempotency_key=?',(idempotency_key,)).fetchone()) or
                    (billing_attempt_id and conn.execute('SELECT 1 FROM usage_ledger WHERE billing_attempt_id=?',(billing_attempt_id,)).fetchone())):
                raise


def record_router_attempts(
    owner_id: str,
    run_id: Optional[str],
    request_id: Optional[str],
    operation: str,
    attempts: List[Any],
    *,
    start_index: int = 0,
) -> None:
    """Persist new ModelRouter AttemptRecords without double-counting."""
    scope_key = run_id or request_id or ""
    for offset, attempt in enumerate(attempts[start_index:], start=start_index):
        if getattr(attempt,'billing_attempt_id',None) or getattr(attempt,'admission_denied',False):
            continue  # Physical provider adapter already persisted and settled this request.
        status = (
            "success_estimated"
            if attempt.success and attempt.usage_estimated
            else "success"
            if attempt.success
            else (attempt.error_type or "error")
        )
        idem = f"run:{scope_key}:{operation}:{offset}" if scope_key else None
        record_usage(
            owner_id=owner_id,
            run_id=run_id,
            request_id=request_id or run_id,
            operation=operation,
            provider="default",
            model=attempt.returned_model or attempt.model,
            input_tokens=attempt.input_tokens,
            output_tokens=attempt.output_tokens,
            cached_tokens=getattr(attempt, "cached_tokens", 0),
            reasoning_tokens=getattr(attempt, "reasoning_tokens", 0),
            latency_ms=getattr(attempt, "latency_ms", 0.0) or (float(getattr(attempt, "elapsed_seconds", 0.0)) * 1000.0),
            status=status,
            usage_is_estimated=bool(attempt.usage_estimated),
            error_type=attempt.error_type,
            idempotency_key=idem,
            auto_price=True,
        )


def get_owner_daily_usage(owner_id: str) -> dict:
    """Compute aggregate usage for owner for the current UTC date."""
    now_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    conn = get_connection()
    cursor = conn.execute(
        f"""
        SELECT COUNT(*) as calls, COUNT({KNOWN_COST_SQL}) as priced_calls,
               SUM(input_tokens) as total_input,
               SUM(output_tokens) as total_output,
               SUM(cached_tokens) as total_cached,
               SUM(reasoning_tokens) as total_reasoning,
               SUM(cost_usd) as total_cost,
               SUM(cost_vnd) as total_cost_vnd
        FROM usage_ledger
        WHERE owner_id = ? AND created_at LIKE ?
        """,
        (owner_id, f"{now_date}%"),
    )
    row = cursor.fetchone()
    return {
        "calls": row["calls"] if row else 0,
        "input_tokens": row["total_input"] or 0,
        "output_tokens": row["total_output"] or 0,
        "cached_tokens": row["total_cached"] or 0,
        "reasoning_tokens": row["total_reasoning"] or 0,
        "cost_usd": float(row["total_cost"]) if row and row["calls"] and row["priced_calls"] == row["calls"] else None,
        "cost_vnd": float(row["total_cost_vnd"]) if row and row["calls"] and row["priced_calls"] == row["calls"] and row["total_cost_vnd"] is not None else None,
    }


def get_usage_window_totals(
    *,
    owner_id: Optional[str] = None,
    window: str = "day",
    conn=None,
) -> Dict[str, Any]:
    """Return token and estimated cost totals for UTC day or UTC month."""
    now = datetime.now(timezone.utc)
    prefix = now.strftime("%Y-%m-%d") if window == "day" else now.strftime("%Y-%m")
    db = conn or get_connection()
    owner_clause = "owner_id = ? AND " if owner_id is not None else ""
    params = (owner_id, f"{prefix}%") if owner_id is not None else (f"{prefix}%",)
    row = db.execute(
        f"""
        SELECT COUNT(*) AS calls,
               COUNT(*) - COUNT({KNOWN_COST_SQL}) AS unpriced_requests,
               COALESCE(SUM(input_tokens), 0) AS input_tokens,
               COALESCE(SUM(output_tokens), 0) AS output_tokens,
               COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
               COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
               COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
               COALESCE(SUM(cost_vnd), 0.0) AS cost_vnd
        FROM usage_ledger
        WHERE {owner_clause}created_at LIKE ?
        """, params,
    ).fetchone()
    in_tok = int(row["input_tokens"] or 0)
    out_tok = int(row["output_tokens"] or 0)
    return {
        "calls": int(row["calls"] or 0),
        "unpriced_requests": int(row["unpriced_requests"] or 0),
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": in_tok + out_tok,
        "cached_tokens": int(row["cached_tokens"] or 0),
        "reasoning_tokens": int(row["reasoning_tokens"] or 0),
        "cost_usd": float(row["cost_usd"] or 0.0),
        "cost_vnd": float(row["cost_vnd"] or 0.0),
    }
