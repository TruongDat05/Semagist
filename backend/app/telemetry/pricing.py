"""Model pricing catalog, historical pricing snapshots, and cost calculation.

Default tariff numbers come from the operator-supplied REFERENCE reference.
Pricing changes create new append-only snapshots so historical usage ledger
records retain exact point-in-time costs.
"""

from datetime import datetime, timezone
import json
import secrets
from typing import Any, Dict, List, Optional

import httpx

from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction


from backend.app.telemetry.cost_reference import REFERENCE_RATES, decimal_cost

DEFAULT_MODEL_PRICING: List[Dict[str, Any]] = [
    {"provider": "default", "model": model, "aliases": list(aliases),
     "input_usd_per_1m": float(incoming), "output_usd_per_1m": float(outgoing),
     "cached_input_usd_per_1m": float(cached) if cached is not None else None,
     "reasoning_usd_per_1m": float(outgoing) if model in ('chat-model-alt', 'chat-model') else None,
     "pricing_source": "operator_supplied_reference_reference",
     "notes": "REFERENCE tariff reference. Cached input and reasoning output are subset counters."}
    for model, cached, incoming, outgoing, aliases in REFERENCE_RATES
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def seed_default_pricing(conn, usd_to_vnd_rate: Optional[float] = None) -> None:
    """Idempotently seed billing_settings and initial model pricing snapshots."""
    rate = usd_to_vnd_rate if usd_to_vnd_rate is not None else get_settings().usd_to_vnd_rate
    now = _now_iso()
    conn.execute(
        """
        INSERT OR IGNORE INTO billing_settings (
            id, usd_to_vnd_rate, daily_budget_usd, monthly_budget_usd,
            alert_threshold_pct, enforce_hard_cap, updated_at, updated_by
        ) VALUES (1, ?, NULL, NULL, 80.0, 1, ?, 'system_seed')
        """,
        (float(rate), now),
    )

    active_by_model = {
        row["model"].lower(): row
        for row in conn.execute("SELECT * FROM model_pricing_snapshots WHERE is_active = 1").fetchall()
    }
    any_by_model = {
        row["model"].lower()
        for row in conn.execute("SELECT model FROM model_pricing_snapshots").fetchall()
    }
    for item in DEFAULT_MODEL_PRICING:
        key = item["model"].lower()
        active = active_by_model.get(key)
        # Startup seeds missing models; it must never alter an existing credit tariff.
        # Provider cost references have their own effective-dated admin registry.
        if active is not None or key in any_by_model:
            continue
        snapshot_id = f"snap_{secrets.token_hex(12)}"
        conn.execute(
            """
            INSERT INTO model_pricing_snapshots (
                snapshot_id, provider, model, aliases_json,
                input_usd_per_1m, output_usd_per_1m, cached_input_usd_per_1m, reasoning_usd_per_1m,
                usd_to_vnd_rate, pricing_source, notes, effective_from, effective_to, is_active, created_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 1, 'system_seed')
            """,
            (
                snapshot_id,
                item["provider"],
                item["model"],
                json.dumps(item["aliases"]),
                item["input_usd_per_1m"],
                item["output_usd_per_1m"],
                item["cached_input_usd_per_1m"],
                item["reasoning_usd_per_1m"],
                float(rate),
                item["pricing_source"],
                item["notes"],
                now,
            ),
        )


def get_billing_settings(conn=None) -> Dict[str, Any]:
    """Return current global billing settings (USD/VND rate and budget limits)."""
    db = conn or get_connection()
    row = db.execute("SELECT * FROM billing_settings WHERE id = 1").fetchone()
    if not row:
        rate = float(get_settings().usd_to_vnd_rate)
        return {
            "usd_to_vnd_rate": rate,
            "daily_budget_usd": None,
            "monthly_budget_usd": None,
            "alert_threshold_pct": 80.0,
            "enforce_hard_cap": True,
            "updated_at": _now_iso(),
            "updated_by": "system_default",
        }
    return {
        "usd_to_vnd_rate": float(row["usd_to_vnd_rate"]),
        "daily_budget_usd": float(row["daily_budget_usd"]) if row["daily_budget_usd"] is not None else None,
        "monthly_budget_usd": float(row["monthly_budget_usd"]) if row["monthly_budget_usd"] is not None else None,
        "alert_threshold_pct": float(row["alert_threshold_pct"]),
        "enforce_hard_cap": bool(row["enforce_hard_cap"]),
        "updated_at": row["updated_at"],
        "updated_by": row["updated_by"],
    }


def update_billing_settings(
    actor_id: str,
    *,
    usd_to_vnd_rate: float,
    daily_budget_usd: Optional[float],
    monthly_budget_usd: Optional[float],
    alert_threshold_pct: float,
    enforce_hard_cap: bool,
) -> Dict[str, Any]:
    """Update global exchange rate and budget caps without code changes."""
    now = _now_iso()
    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO billing_settings (
                id, usd_to_vnd_rate, daily_budget_usd, monthly_budget_usd,
                alert_threshold_pct, enforce_hard_cap, updated_at, updated_by
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                usd_to_vnd_rate = excluded.usd_to_vnd_rate,
                daily_budget_usd = excluded.daily_budget_usd,
                monthly_budget_usd = excluded.monthly_budget_usd,
                alert_threshold_pct = excluded.alert_threshold_pct,
                enforce_hard_cap = excluded.enforce_hard_cap,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (
                float(usd_to_vnd_rate),
                float(daily_budget_usd) if daily_budget_usd is not None else None,
                float(monthly_budget_usd) if monthly_budget_usd is not None else None,
                float(alert_threshold_pct),
                1 if enforce_hard_cap else 0,
                now,
                actor_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO admin_audit_logs (actor_id, action, target_id, details_json, created_at)
            VALUES (?, 'update_billing_settings', 'system', ?, ?)
            """,
            (
                actor_id,
                json.dumps(
                    {
                        "usd_to_vnd_rate": usd_to_vnd_rate,
                        "daily_budget_usd": daily_budget_usd,
                        "monthly_budget_usd": monthly_budget_usd,
                        "alert_threshold_pct": alert_threshold_pct,
                        "enforce_hard_cap": enforce_hard_cap,
                    }
                ),
                now,
            ),
        )
        return get_billing_settings(conn)


def _snapshot_to_dict(row) -> Dict[str, Any]:
    return {
        "snapshot_id": row["snapshot_id"],
        "provider": row["provider"],
        "model": row["model"],
        "aliases": json.loads(row["aliases_json"] or "[]"),
        "input_usd_per_1m": float(row["input_usd_per_1m"]),
        "output_usd_per_1m": float(row["output_usd_per_1m"]),
        "cached_input_usd_per_1m": float(row["cached_input_usd_per_1m"]) if row["cached_input_usd_per_1m"] is not None else None,
        "reasoning_usd_per_1m": float(row["reasoning_usd_per_1m"]) if row["reasoning_usd_per_1m"] is not None else None,
        "usd_to_vnd_rate": float(row["usd_to_vnd_rate"]),
        "pricing_source": row["pricing_source"],
        "notes": row["notes"],
        "effective_from": row["effective_from"],
        "effective_to": row["effective_to"],
        "is_active": bool(row["is_active"]),
        "created_by": row["created_by"],
    }


def get_active_pricing_snapshot(
    model: str,
    provider: Optional[str] = None,
    conn=None,
) -> Optional[Dict[str, Any]]:
    """Find the active pricing snapshot matching model name or alias."""
    if not model:
        return None
    db = conn or get_connection()
    rows = db.execute(
        "SELECT * FROM model_pricing_snapshots WHERE is_active = 1 ORDER BY effective_from DESC"
    ).fetchall()
    needle = model.strip().lower()
    short_needle = needle.split("/")[-1]
    prov = (provider or "").strip().lower()
    generic_match = prov in ("", "default", "gateway", "configured")

    # Exact canonical match first
    for row in rows:
        if not generic_match and row["provider"].lower() != prov:
            continue
        if row["model"].lower() == needle:
            return _snapshot_to_dict(row)

    # Alias match or short model suffix match
    for row in rows:
        if not generic_match and row["provider"].lower() != prov:
            continue
        aliases = [a.lower() for a in json.loads(row["aliases_json"] or "[]")]
        if needle in aliases or short_needle == row["model"].lower():
            return _snapshot_to_dict(row)

    return None


def compute_cost_for_usage(
    *,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
    reasoning_tokens: int = 0,
    provider: Optional[str] = None,
    conn=None,
) -> Dict[str, Any]:
    """Calculate USD and VND cost from the active pricing snapshot.

    Never invents prices for unconfigured or legacy models; returns priced=False
    with cost_usd=None when no snapshot exists.
    """
    db = conn or get_connection()
    snapshot = get_active_pricing_snapshot(model, provider=provider, conn=db)
    billing = get_billing_settings(db)
    rate = float(billing["usd_to_vnd_rate"])

    if not snapshot:
        return {
            "priced": False,
            "snapshot_id": None,
            "cost_usd": None,
            "cost_vnd": None,
            "usd_to_vnd_rate": rate,
            "cost_is_estimated": False,
        }

    safe_in = max(0, int(input_tokens or 0))
    safe_out = max(0, int(output_tokens or 0))
    # OpenAI-compatible usage treats cached tokens as part of prompt tokens,
    # and reasoning tokens as part of completion/output tokens. Never add
    # either detail counter twice. REFERENCE invoice semantics remain reconcilable.
    safe_cached = min(max(0, int(cached_tokens or 0)), safe_in)
    cached_rate = (
        snapshot["cached_input_usd_per_1m"]
        if snapshot["cached_input_usd_per_1m"] is not None
        else snapshot["input_usd_per_1m"]
    )
    cost_usd = float(decimal_cost(safe_in, safe_out, safe_cached,
                                  snapshot["input_usd_per_1m"], cached_rate,
                                  snapshot["output_usd_per_1m"]))
    cost_vnd = cost_usd * rate
    return {
        "priced": True,
        "snapshot_id": snapshot["snapshot_id"],
        "cost_usd": round(cost_usd, 10),
        "cost_vnd": round(cost_vnd, 4),
        "usd_to_vnd_rate": rate,
        "cost_is_estimated": True,
    }


def create_pricing_snapshot(
    actor_id: str,
    *,
    provider: str,
    model: str,
    input_usd_per_1m: float,
    output_usd_per_1m: float,
    cached_input_usd_per_1m: Optional[float] = None,
    reasoning_usd_per_1m: Optional[float] = None,
    aliases: Optional[List[str]] = None,
    pricing_source: str = "admin_override",
    notes: str = "",
) -> Dict[str, Any]:
    """Retire previous active snapshot for model and create a new immutable snapshot."""
    now = _now_iso()
    snapshot_id = f"snap_{secrets.token_hex(12)}"
    clean_provider = provider.strip().lower() or "default"
    clean_model = model.strip()
    with transaction() as conn:
        billing = get_billing_settings(conn)
        rate = float(billing["usd_to_vnd_rate"])
        prev = conn.execute(
            "SELECT snapshot_id, aliases_json FROM model_pricing_snapshots WHERE LOWER(model)=? AND is_active=1 ORDER BY effective_from DESC LIMIT 1",
            (clean_model.lower(),),
        ).fetchone()
        merged_aliases = aliases if aliases is not None else (json.loads(prev["aliases_json"]) if prev else [])
        conn.execute(
            "UPDATE model_pricing_snapshots SET is_active=0, effective_to=? WHERE LOWER(model)=? AND is_active=1",
            (now, clean_model.lower()),
        )
        conn.execute(
            """
            INSERT INTO model_pricing_snapshots (
                snapshot_id, provider, model, aliases_json,
                input_usd_per_1m, output_usd_per_1m, cached_input_usd_per_1m, reasoning_usd_per_1m,
                usd_to_vnd_rate, pricing_source, notes, effective_from, effective_to, is_active, created_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 1, ?)
            """,
            (
                snapshot_id,
                clean_provider,
                clean_model,
                json.dumps(merged_aliases),
                float(input_usd_per_1m),
                float(output_usd_per_1m),
                float(cached_input_usd_per_1m) if cached_input_usd_per_1m is not None else None,
                float(reasoning_usd_per_1m) if reasoning_usd_per_1m is not None else None,
                rate,
                pricing_source.strip() or "admin_override",
                notes.strip(),
                now,
                actor_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO admin_audit_logs (actor_id, action, target_id, details_json, created_at)
            VALUES (?, 'create_pricing_snapshot', ?, ?, ?)
            """,
            (
                actor_id,
                clean_model,
                json.dumps(
                    {
                        "snapshot_id": snapshot_id,
                        "provider": clean_provider,
                        "input_usd_per_1m": input_usd_per_1m,
                        "output_usd_per_1m": output_usd_per_1m,
                        "cached_input_usd_per_1m": cached_input_usd_per_1m,
                    }
                ),
                now,
            ),
        )
        row = conn.execute("SELECT * FROM model_pricing_snapshots WHERE snapshot_id=?", (snapshot_id,)).fetchone()
        return _snapshot_to_dict(row)


def list_pricing_snapshots(conn=None) -> Dict[str, Any]:
    """Return active pricing snapshots, full historical snapshots, and billing config."""
    db = conn or get_connection()
    active_rows = db.execute(
        "SELECT * FROM model_pricing_snapshots WHERE is_active = 1 ORDER BY model ASC"
    ).fetchall()
    history_rows = db.execute(
        "SELECT * FROM model_pricing_snapshots ORDER BY effective_from DESC LIMIT 200"
    ).fetchall()
    from backend.app.telemetry.admin_reporting import model_catalog
    from backend.app.telemetry.cost_reference import canonical_model
    active_models = set(model_catalog(db)['active'])
    return {
        "billing": get_billing_settings(db),
        "active": [_snapshot_to_dict(r) for r in active_rows if canonical_model(r['model']) in active_models],
        "archived": [_snapshot_to_dict(r) for r in active_rows if canonical_model(r['model']) not in active_models],
        "history": [_snapshot_to_dict(r) for r in history_rows],
    }


async def fetch_live_model_rates() -> List[Dict[str, Any]]:
    """Query configured /v1/models endpoint to verify current published per-token pricing."""
    settings = get_settings()
    if not settings.api_url or not settings.api_key:
        raise ValueError("API_URL and API_KEY must be configured.")
    base = settings.api_url.rstrip("/").removesuffix("/v1")
    url = f"{base}/v1/models"
    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.get(url, headers={"Authorization": f"Bearer {settings.api_key}"})
        res.raise_for_status()
        payload = res.json()
    models = []
    for item in payload.get("data", []):
        if not isinstance(item, dict) or not item.get("id"):
            continue
        pricing = item.get("pricing") or {}
        prompt_per_token = float(pricing.get("prompt") or 0.0)
        completion_per_token = float(pricing.get("completion") or 0.0)
        raw_cached = (
            pricing.get("input_cache_read")
            if pricing.get("input_cache_read") is not None
            else pricing.get("cached_input")
            if pricing.get("cached_input") is not None
            else pricing.get("cache_read")
        )
        cached_per_1m = (
            round(float(raw_cached) * 1_000_000.0, 6)
            if raw_cached is not None and float(raw_cached) >= 0
            else None
        )
        models.append(
            {
                "model": item["id"],
                "canonical_slug": item.get("canonical_slug", ""),
                "context_length": item.get("context_length"),
                "input_usd_per_1m": round(prompt_per_token * 1_000_000.0, 6),
                "output_usd_per_1m": round(completion_per_token * 1_000_000.0, 6),
                "cached_input_usd_per_1m": cached_per_1m,
                "raw_pricing": pricing,
            }
        )
    return models
