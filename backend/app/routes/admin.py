"""RBAC-protected Administrator API: analytics, user governance, AI tokens, pricing, and budgets."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import io
import json
import math
import re
import time
import unicodedata
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.core.db import get_connection, transaction
from backend.app.core.limits import get_remaining_quotas, get_user_limits
from backend.app.core.security import require_admin, require_super_admin
from backend.app.routes.accounts import ensure_governance, fetch_account, revoke_sessions
from backend.app.telemetry.pricing import (
    create_pricing_snapshot,
    fetch_live_model_rates,
    get_active_pricing_snapshot,
    get_billing_settings,
    list_pricing_snapshots,
    update_billing_settings,
)
from backend.app.telemetry.usage import KNOWN_COST_SQL, configured_usage_models, configured_usage_provider, get_usage_window_totals

router = APIRouter(prefix="/admin", tags=["admin"])

_SUCCESS_STATUSES = ("success", "success_estimated")


def _usage_filter(scope: str, model: str = "all", owner_id: Optional[str] = None,
                  operation: str = "all") -> tuple[str, list]:
    """Share the consumption scope between overview, ledger and CSV export."""
    clauses, params = [], []
    aliases = configured_usage_models()
    if scope == "current":
        clauses += ["LOWER(COALESCE(u.admin_provider_identity,u.provider)) = ?",
                    f"LOWER(u.model) IN ({','.join('?' for _ in aliases) or 'NULL'})"]
        params += [configured_usage_provider()] + list(aliases)
    if model != "all":
        names = [name for name, canonical in aliases.items() if canonical == model] if scope == "current" else []
        names = names or [model.lower()]
        clauses.append(f"LOWER(u.model) IN ({','.join('?' for _ in names)})")
        params += names
    if owner_id:
        clauses.append("u.owner_id = ?")
        params.append(owner_id)
    if operation != "all":
        clauses.append("u.operation = ?")
        params.append(operation)
    return " AND ".join(clauses) or "1=1", params


def _safe_csv_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula injection (=, +, -, @, tab, CR) on text CSV cells."""
    if value is None:
        return ""
    if isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _csv_response(filename: str, headers: List[str], rows: List[List[Any]]) -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_safe_csv_cell(v) for v in row])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _parse_date_range(
    range_name: str,
    date_from: Optional[str],
    date_to: Optional[str],
) -> tuple[date, date]:
    today = datetime.now(timezone.utc).date()
    if range_name == "custom" and (date_from or date_to):
        try:
            start_d = date.fromisoformat(date_from) if date_from else (today - timedelta(days=29))
            end_d = date.fromisoformat(date_to) if date_to else today
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid date format. Expected YYYY-MM-DD.") from exc
        if start_d > end_d:
            raise HTTPException(status_code=400, detail="date_from must be on or before date_to.")
        if (end_d - start_d).days > 366:
            raise HTTPException(status_code=400, detail="Custom date range cannot exceed 366 days.")
        return start_d, end_d

    if range_name == "all":
        first = get_connection().execute("SELECT MIN(created_at) FROM usage_ledger").fetchone()[0]
        return (date.fromisoformat(first[:10]) if first else today), today
    days_map = {"today": 1, "7d": 7, "30d": 30, "90d": 90}
    days = days_map.get(range_name, 30)
    return today - timedelta(days=days - 1), today


def _date_bounds_utc(start_d: date, end_d: date) -> tuple[float, float]:
    start_dt = datetime(start_d.year, start_d.month, start_d.day, tzinfo=timezone.utc)
    end_excl_dt = datetime(end_d.year, end_d.month, end_d.day, tzinfo=timezone.utc) + timedelta(days=1)
    return start_dt.timestamp(), end_excl_dt.timestamp()


def _compute_p95(values: List[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return round(float(ordered[idx]), 2)


def _iso_day(value: str) -> str:
    return (value or "")[:10]


def _effective_vnd(cost_usd: Optional[float], cost_vnd: Optional[float], fallback_rate: float) -> float:
    if cost_vnd is not None:
        return float(cost_vnd)
    if cost_usd is not None:
        return float(cost_usd) * fallback_rate
    return 0.0


def _fold_search(value: str) -> str:
    """Fold Vietnamese and accented characters for forgiving prefix/substring search."""
    text = (value or "").strip().replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


class AccountStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool
    reason: str = Field(default="", max_length=300)


class AccountRoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "admin", "super_admin"]


class AccountProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str = Field(default="", max_length=120)
    username: str = Field(default="", max_length=40)

    @field_validator("full_name", mode="before")
    @classmethod
    def _clean_full_name(cls, v: Any) -> str:
        return str(v or "").strip()

    @field_validator("username", mode="before")
    @classmethod
    def _clean_username(cls, v: Any) -> str:
        handle = str(v or "").strip().lstrip("@").lower()
        if not handle:
            return ""
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{1,31}", handle):
            raise ValueError("Username must be 2–32 characters using letters, numbers, '.', '_' or '-'.")
        return handle


class UserLimitsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    daily_agent_turns_limit: Optional[int] = Field(default=None, ge=-1, le=1000000)
    daily_new_indexes_limit: Optional[int] = Field(default=None, ge=-1, le=100000)
    daily_semantic_retrievals_limit: Optional[int] = Field(default=None, ge=-1, le=1000000)
    daily_token_limit: Optional[int] = Field(default=None, ge=0, le=1_000_000_000)
    monthly_token_limit: Optional[int] = Field(default=None, ge=0, le=10_000_000_000)
    daily_cost_limit_usd: Optional[float] = Field(default=None, ge=0.0, le=100000.0)
    monthly_cost_limit_usd: Optional[float] = Field(default=None, ge=0.0, le=1000000.0)


class PricingSnapshotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(min_length=1, max_length=60)
    model: str = Field(min_length=1, max_length=150)
    input_usd_per_1m: float = Field(ge=0.0, le=10000.0)
    output_usd_per_1m: float = Field(ge=0.0, le=10000.0)
    cached_input_usd_per_1m: Optional[float] = Field(default=None, ge=0.0, le=10000.0)
    reasoning_usd_per_1m: Optional[float] = Field(default=None, ge=0.0, le=10000.0)
    aliases: Optional[List[str]] = None
    pricing_source: str = Field(default="admin_override", max_length=100)
    notes: str = Field(default="", max_length=500)


class BudgetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    usd_to_vnd_rate: float = Field(gt=0.0, le=1000000.0)
    daily_budget_usd: Optional[float] = Field(default=None, ge=0.0, le=10000000.0)
    monthly_budget_usd: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    alert_threshold_pct: float = Field(default=80.0, ge=1.0, le=100.0)
    enforce_hard_cap: bool = True


class SyncPricingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    apply: bool = False


def _audit(conn, actor_id: str, action: str, target_id: str, details: Dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO admin_audit_logs (actor_id, action, target_id, details_json, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (actor_id, action, target_id, json.dumps(details), datetime.now(timezone.utc).isoformat()),
    )


def _fetch_users_rows(
    conn,
    *,
    q: str = "",
    role: str = "all",
    status_filter: str = "all",
    verified: str = "all",
    method: str = "all",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    sort: str = "created_desc",
) -> List[Dict[str, Any]]:
    now = time.time()
    billing = get_billing_settings(conn)
    rate = float(billing["usd_to_vnd_rate"])

    acct_cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
    has_username = "username" in acct_cols
    username_expr = "COALESCE(a.username, '') AS username" if has_username else "'' AS username"
    accounts = conn.execute(
        f"""
        SELECT a.account_id, a.email, a.full_name, {username_expr}, a.phone, a.research_interests,
               a.verified, a.created_at, a.password_hash,
               COALESCE(g.role, 'user') AS role,
               COALESCE(g.is_active, 1) AS is_active,
               COALESCE(g.must_change_password, 0) AS must_change_password,
               COALESCE(g.registration_method, 'email') AS registration_method,
               COALESCE(g.last_active_at, a.created_at) AS last_active_at
        FROM accounts a
        LEFT JOIN account_governance g ON g.account_id = a.account_id
        """
    ).fetchall()

    identities_map: Dict[str, List[str]] = {}
    for row in conn.execute("SELECT owner_id, provider FROM identities").fetchall():
        identities_map.setdefault(row["owner_id"], []).append(row["provider"])

    sessions_map = {
        row["account_id"]: int(row["cnt"])
        for row in conn.execute(
            "SELECT account_id, COUNT(*) AS cnt FROM account_sessions WHERE expires_at > ? GROUP BY account_id",
            (now,),
        ).fetchall()
    }

    limits_map = {
        row["account_id"]: {
            "daily_agent_turns_limit": row["daily_agent_turns_limit"],
            "daily_new_indexes_limit": row["daily_new_indexes_limit"],
            "daily_semantic_retrievals_limit": row["daily_semantic_retrievals_limit"],
            "daily_token_limit": row["daily_token_limit"],
            "monthly_token_limit": row["monthly_token_limit"],
            "daily_cost_limit_usd": float(row["daily_cost_limit_usd"]) if row["daily_cost_limit_usd"] is not None else None,
            "monthly_cost_limit_usd": float(row["monthly_cost_limit_usd"]) if row["monthly_cost_limit_usd"] is not None else None,
        }
        for row in conn.execute("SELECT * FROM user_limits").fetchall()
    }

    from backend.app.telemetry.admin_reporting import admin_usage_rows
    ledger_rows = list(admin_usage_rows(conn, f"""
        SELECT u.*, {KNOWN_COST_SQL} known_cost,h.status hold_status
        FROM usage_ledger u LEFT JOIN credit_holds h ON h.hold_id=u.billing_attempt_id
        """))

    usage_by_owner: Dict[str, Dict[str, Any]] = {}
    for row in ledger_rows:
        created_day = _iso_day(row["created_at"])
        if date_from and created_day < date_from:
            continue
        if date_to and created_day > date_to:
            continue
        owner = row["owner_id"]
        bucket = usage_by_owner.setdefault(
            owner,
            {
                "input_tokens": 0,
                "output_tokens": 0,
                "cached_tokens": 0,
                "reasoning_tokens": 0,
                "request_count": 0,
                "failed_count": 0,
                "cost_usd": 0.0,
                "cost_vnd": 0.0,
                "unpriced_requests": 0,
            },
        )
        bucket["input_tokens"] += int(row["input_tokens"] or 0)
        bucket["output_tokens"] += int(row["output_tokens"] or 0)
        bucket["cached_tokens"] += int(row["cached_tokens"] or 0)
        bucket["reasoning_tokens"] += int(row["reasoning_tokens"] or 0)
        bucket["request_count"] += 1
        bucket["unpriced_requests"] += int(row["cost_usd"] is None)
        if (row["status"] or "") not in _SUCCESS_STATUSES:
            bucket["failed_count"] += 1
        c_usd = float(row["cost_usd"] or 0.0)
        bucket["cost_usd"] += c_usd
        bucket["cost_vnd"] += _effective_vnd(row["cost_usd"], row["cost_vnd"], rate)

    needle = q.strip().lower()
    items: List[Dict[str, Any]] = []
    for row in accounts:
        acct_id = row["account_id"]
        acct_role = row["role"]
        acct_active = bool(row["is_active"])
        acct_verified = bool(row["verified"])
        reg_method = row["registration_method"]
        if role != "all" and acct_role != role:
            continue
        if status_filter == "active" and not acct_active:
            continue
        if status_filter == "suspended" and acct_active:
            continue
        if verified == "verified" and not acct_verified:
            continue
        if verified == "unverified" and acct_verified:
            continue
        if method != "all" and reg_method != method:
            continue
        if needle:
            raw_hay = f"{row['email']} {row['full_name']} {row['username']} @{row['username']} {acct_id}".lower()
            folded_hay = _fold_search(f"{row['email']} {row['full_name']} {row['username']}")
            folded_needle = _fold_search(needle).lstrip("@")
            if needle not in raw_hay and (not folded_needle or folded_needle not in folded_hay):
                continue

        stats = usage_by_owner.get(
            acct_id,
            {
                "input_tokens": 0,
                "output_tokens": 0,
                "cached_tokens": 0,
                "reasoning_tokens": 0,
                "request_count": 0,
                "failed_count": 0,
                "cost_usd": 0.0,
                "cost_vnd": 0.0,
            },
        )
        providers = sorted(set(identities_map.get(acct_id, [])))
        items.append(
            {
                "account_id": acct_id,
                "email": row["email"],
                "full_name": row["full_name"],
                "username": row["username"] or "",
                "phone": row["phone"],
                "research_interests": row["research_interests"],
                "verified": acct_verified,
                "role": acct_role,
                "is_active": acct_active,
                "must_change_password": bool(row["must_change_password"]),
                "has_password": bool(row["password_hash"]),
                "registration_method": reg_method,
                "providers": providers,
                "created_at": datetime.fromtimestamp(float(row["created_at"]), tz=timezone.utc).isoformat(),
                "last_active_at": datetime.fromtimestamp(float(row["last_active_at"]), tz=timezone.utc).isoformat(),
                "created_ts": float(row["created_at"]),
                "last_active_ts": float(row["last_active_at"]),
                "active_sessions": sessions_map.get(acct_id, 0),
                "input_tokens": stats["input_tokens"],
                "output_tokens": stats["output_tokens"],
                "cached_tokens": stats["cached_tokens"],
                "reasoning_tokens": stats["reasoning_tokens"],
                "total_tokens": stats["input_tokens"] + stats["output_tokens"],
                "request_count": stats["request_count"],
                "failed_count": stats["failed_count"],
                "cost_usd": round(stats["cost_usd"], 10),
                "cost_vnd": round(stats["cost_vnd"], 2),
                "unpriced_requests": stats.get("unpriced_requests", 0),
                "limits": limits_map.get(
                    acct_id,
                    {
                        "daily_agent_turns_limit": None,
                        "daily_new_indexes_limit": None,
                        "daily_semantic_retrievals_limit": None,
                        "daily_token_limit": None,
                        "monthly_token_limit": None,
                        "daily_cost_limit_usd": None,
                        "monthly_cost_limit_usd": None,
                    },
                ),
            }
        )

    if sort == "name_asc":
        items.sort(key=lambda x: ((x.get("full_name") or x.get("username") or x["email"]).lower(), x["email"].lower()))
    else:
        sort_key_map = {
            "created_desc": lambda x: x["created_ts"],
            "last_active_desc": lambda x: x["last_active_ts"],
            "tokens_desc": lambda x: x["total_tokens"],
            "cost_desc": lambda x: x["cost_usd"],
        }
        items.sort(key=sort_key_map.get(sort, sort_key_map["created_desc"]), reverse=True)
    return items


@router.get("/overview")
async def admin_overview(
    range: str = Query(default="30d"),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    scope: Literal["current", "all"] = Query(default="current"),
    model: str = Query(default="all"),
    owner_id: Optional[str] = Query(default=None),
    operation: str = Query(default="all"),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Return user analytics, AI token/latency metrics, cost metrics, and budget alerts."""
    start_d, end_d = _parse_date_range(range, date_from, date_to)
    start_ts, end_excl_ts = _date_bounds_utc(start_d, end_d)
    conn = get_connection()
    now = time.time()
    billing = get_billing_settings(conn)
    rate = float(billing["usd_to_vnd_rate"])

    acct_cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
    overview_user_expr = "COALESCE(a.username, '') AS username" if "username" in acct_cols else "'' AS username"
    acct_rows = conn.execute(
        f"""
        SELECT a.account_id, a.email, a.full_name, {overview_user_expr}, a.verified, a.created_at,
               COALESCE(g.role, 'user') AS role,
               COALESCE(g.is_active, 1) AS is_active,
               COALESCE(g.registration_method, 'email') AS registration_method,
               COALESCE(g.last_active_at, a.created_at) AS last_active_at
        FROM accounts a
        LEFT JOIN account_governance g ON g.account_id = a.account_id
        """
    ).fetchall()

    active_sess_rows = conn.execute(
        "SELECT account_id, COUNT(*) AS cnt, MAX(authenticated_at) AS latest_auth FROM account_sessions WHERE expires_at > ? GROUP BY account_id",
        (now,),
    ).fetchall()
    active_sessions_total = sum(int(r["cnt"]) for r in active_sess_rows)
    accounts_with_session = {r["account_id"] for r in active_sess_rows}

    day_ago = now - 86400
    week_ago = now - 7 * 86400
    month_ago = now - 30 * 86400
    online_cutoff = now - 900  # 15 minutes
    today_d = datetime.now(timezone.utc).date()
    today_str = today_d.isoformat()
    today_start_ts = datetime(today_d.year, today_d.month, today_d.day, tzinfo=timezone.utc).timestamp()

    total_users = len(acct_rows)
    verified_users = sum(1 for r in acct_rows if r["verified"])
    unverified_users = total_users - verified_users
    active_accounts = sum(1 for r in acct_rows if r["is_active"])
    suspended_accounts = total_users - active_accounts
    dau_ids = {r["account_id"] for r in acct_rows if float(r["last_active_at"]) >= day_ago}
    wau_ids = {r["account_id"] for r in acct_rows if float(r["last_active_at"]) >= week_ago}
    mau_ids = {r["account_id"] for r in acct_rows if float(r["last_active_at"]) >= month_ago}

    # Include accounts executing AI requests within the last 24h / 7d / 30d as active too
    day_iso = datetime.fromtimestamp(day_ago, tz=timezone.utc).isoformat()
    week_iso = datetime.fromtimestamp(week_ago, tz=timezone.utc).isoformat()
    month_iso = datetime.fromtimestamp(month_ago, tz=timezone.utc).isoformat()
    for row in conn.execute("SELECT owner_id, MAX(created_at) AS last_use FROM usage_ledger GROUP BY owner_id").fetchall():
        if row["last_use"] >= day_iso:
            dau_ids.add(row["owner_id"])
        if row["last_use"] >= week_iso:
            wau_ids.add(row["owner_id"])
        if row["last_use"] >= month_iso:
            mau_ids.add(row["owner_id"])

    online_users = sum(
        1
        for r in acct_rows
        if r["is_active"]
        and float(r["last_active_at"]) >= online_cutoff
        and r["account_id"] in accounts_with_session
    )
    new_in_range = sum(1 for r in acct_rows if start_ts <= float(r["created_at"]) < end_excl_ts)
    new_today = sum(1 for r in acct_rows if float(r["created_at"]) >= today_start_ts)

    reg_methods: Dict[str, int] = {"email": 0, "google": 0, "github": 0}
    for r in acct_rows:
        m = (r["registration_method"] or "email").lower()
        reg_methods[m] = reg_methods.get(m, 0) + 1

    # Calendar day series initialization
    all_days: List[str] = []
    cur_d = start_d
    while cur_d <= end_d:
        all_days.append(cur_d.isoformat())
        cur_d += timedelta(days=1)

    baseline_users = sum(1 for r in acct_rows if float(r["created_at"]) < start_ts)
    new_by_day: Dict[str, int] = {d: 0 for d in all_days}
    for r in acct_rows:
        cts = float(r["created_at"])
        if start_ts <= cts < end_excl_ts:
            d_key = datetime.fromtimestamp(cts, tz=timezone.utc).date().isoformat()
            if d_key in new_by_day:
                new_by_day[d_key] += 1

    acct_email_map = {
        r["account_id"]: {
            "email": r["email"],
            "full_name": r["full_name"],
            "username": r["username"] or "",
            "role": r["role"],
        }
        for r in acct_rows
    }

    usage_where, usage_params = _usage_filter(scope, model, owner_id, operation)
    model_aliases = configured_usage_models()
    from backend.app.telemetry.admin_reporting import admin_usage_rows
    ledger_rows = list(admin_usage_rows(conn, f"""
        SELECT u.*, {KNOWN_COST_SQL} known_cost,h.status hold_status
        FROM usage_ledger u LEFT JOIN credit_holds h ON h.hold_id=u.billing_attempt_id WHERE {usage_where}
        """, usage_params))

    daily_token_map: Dict[str, Dict[str, Any]] = {
        d: {
            "date": d,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
            "requests": 0,
            "failed_requests": 0,
            "cost_usd": 0.0,
            "cost_vnd": 0.0,
            "active_owners": set(),
        }
        for d in all_days
    }
    by_model: Dict[tuple[str, str], Dict[str, Any]] = {}
    by_user: Dict[str, Dict[str, Any]] = {}
    by_operation: Dict[str, Dict[str, Any]] = {}
    by_role: Dict[str, Dict[str, Any]] = {}

    total_in = total_out = total_cached = total_reasoning = 0
    req_count = success_count = failed_count = 0
    estimated_usage_reqs = provider_reported_reqs = 0
    estimated_cost_reqs = provider_billed_reqs = unpriced_reqs = 0
    total_cost_usd = 0.0
    total_cost_vnd = 0.0
    latencies: List[float] = []

    start_d_str = start_d.isoformat()
    end_d_str = end_d.isoformat()

    for r in ledger_rows:
        c_day = _iso_day(r["created_at"])
        if not (start_d_str <= c_day <= end_d_str):
            continue

        in_t = int(r["input_tokens"] or 0)
        out_t = int(r["output_tokens"] or 0)
        cached_t = int(r["cached_tokens"] or 0)
        reason_t = int(r["reasoning_tokens"] or 0)
        lat = float(r["latency_ms"] or 0.0)
        c_usd = float(r["cost_usd"]) if r["cost_usd"] is not None else None
        c_vnd = _effective_vnd(c_usd, r["cost_vnd"], rate)
        is_ok = (r["status"] or "") in _SUCCESS_STATUSES

        total_in += in_t
        total_out += out_t
        total_cached += cached_t
        total_reasoning += reason_t
        req_count += 1
        if is_ok:
            success_count += 1
        else:
            failed_count += 1
        if r["usage_is_estimated"]:
            estimated_usage_reqs += 1
        else:
            provider_reported_reqs += 1

        if c_usd is None:
            unpriced_reqs += 1
        else:
            total_cost_usd += c_usd
            total_cost_vnd += c_vnd
            if r["cost_is_estimated"]:
                estimated_cost_reqs += 1
            else:
                provider_billed_reqs += 1

        if lat > 0:
            latencies.append(lat)

        day_bucket = daily_token_map.get(c_day)
        if day_bucket is not None:
            day_bucket["input_tokens"] += in_t
            day_bucket["output_tokens"] += out_t
            day_bucket["cached_tokens"] += cached_t
            day_bucket["reasoning_tokens"] += reason_t
            day_bucket["total_tokens"] += in_t + out_t
            day_bucket["requests"] += 1
            if not is_ok:
                day_bucket["failed_requests"] += 1
            day_bucket["cost_usd"] += c_usd or 0.0
            day_bucket["cost_vnd"] += c_vnd
            day_bucket["active_owners"].add(r["owner_id"])

        display_model = model_aliases.get((r["model"] or "").lower(), r["model"]) if scope == "current" else (r["model"] or "unknown")
        provider = configured_usage_provider() if scope == "current" else (r["provider"] or "unknown")
        uid = r["owner_id"]
        account = acct_email_map.get(uid, {})
        dimensions = [
            (by_model, (provider, display_model), {"model": display_model, "provider": provider}),
            (by_user, uid, {
                "account_id": uid,
                "email": account.get("email", uid),
                "full_name": account.get("full_name", "Workspace User"),
                "username": account.get("username", ""),
                "role": account.get("role", "user"),
            }),
            (by_operation, r["operation"], {"label": r["operation"]}),
            (by_role, account.get("role", "user"), {"label": account.get("role", "user")}),
        ]
        for buckets, key, metadata in dimensions:
            bucket = buckets.setdefault(key, {
                **metadata, "request_count": 0, "failed_count": 0,
                "input_tokens": 0, "output_tokens": 0, "cached_tokens": 0,
                "reasoning_tokens": 0, "total_tokens": 0, "cost_usd": 0.0,
                "cost_vnd": 0.0, "unpriced_requests": 0, "latencies": [],
            })
            bucket["request_count"] += 1
            bucket["failed_count"] += int(not is_ok)
            bucket["input_tokens"] += in_t
            bucket["output_tokens"] += out_t
            bucket["cached_tokens"] += cached_t
            bucket["reasoning_tokens"] += reason_t
            bucket["total_tokens"] += in_t + out_t
            bucket["cost_usd"] += c_usd or 0.0
            bucket["cost_vnd"] += c_vnd
            bucket["unpriced_requests"] += int(c_usd is None)
            if lat > 0:
                bucket["latencies"].append(lat)

    growth_series: List[Dict[str, Any]] = []
    daily_series: List[Dict[str, Any]] = []
    running_users = baseline_users
    for d in all_days:
        n_u = new_by_day.get(d, 0)
        running_users += n_u
        db_row = daily_token_map[d]
        growth_series.append(
            {
                "date": d,
                "new_users": n_u,
                "cumulative_users": running_users,
                "active_users": len(db_row["active_owners"]),
            }
        )
        daily_series.append(
            {
                "date": d,
                "input_tokens": db_row["input_tokens"],
                "output_tokens": db_row["output_tokens"],
                "cached_tokens": db_row["cached_tokens"],
                "reasoning_tokens": db_row["reasoning_tokens"],
                "total_tokens": db_row["total_tokens"],
                "requests": db_row["requests"],
                "failed_requests": db_row["failed_requests"],
                "cost_usd": round(db_row["cost_usd"], 10),
                "cost_vnd": round(db_row["cost_vnd"], 2),
            }
        )

    def summarize(buckets):
        result = []
        for bucket in buckets.values():
            lats = bucket.pop("latencies")
            bucket["error_rate_pct"] = round(100 * bucket["failed_count"] / bucket["request_count"], 2)
            bucket["avg_latency_ms"] = round(sum(lats) / len(lats), 2) if lats else 0.0
            bucket["p95_latency_ms"] = _compute_p95(lats)
            bucket["cost_usd"] = round(bucket["cost_usd"], 10)
            bucket["cost_vnd"] = round(bucket["cost_vnd"], 2)
            result.append(bucket)
        return sorted(result, key=lambda row: (row["total_tokens"], row["request_count"]), reverse=True)

    model_list = summarize(by_model)
    user_list = sorted(summarize(by_user), key=lambda row: (row["cost_usd"], row["total_tokens"]), reverse=True)
    # Global UTC day / 7d / month totals for fixed KPI comparisons & alerts
    day_totals = get_usage_window_totals(owner_id=None, window="day", conn=conn)
    month_totals = get_usage_window_totals(owner_id=None, window="month", conn=conn)
    week_start_str = (today_d - timedelta(days=6)).isoformat()
    week_tokens = sum(
        int(r["input_tokens"] or 0) + int(r["output_tokens"] or 0)
        for r in ledger_rows
        if week_start_str <= _iso_day(r["created_at"]) <= today_str
    )

    alerts: List[Dict[str, Any]] = []
    threshold_ratio = float(billing["alert_threshold_pct"]) / 100.0
    if billing["daily_budget_usd"] is not None and billing["daily_budget_usd"] > 0:
        pct = (day_totals["cost_usd"] / float(billing["daily_budget_usd"])) * 100.0
        if day_totals["cost_usd"] >= float(billing["daily_budget_usd"]):
            alerts.append(
                {
                    "severity": "critical",
                    "scope": "global_daily_budget",
                    "title": "Global daily budget reached",
                    "message": f"Daily spending ${day_totals['cost_usd']:.4f} has reached the ${billing['daily_budget_usd']:.2f} daily cap ({pct:.1f}%).",
                    "percent": round(pct, 1),
                }
            )
        elif day_totals["cost_usd"] >= float(billing["daily_budget_usd"]) * threshold_ratio:
            alerts.append(
                {
                    "severity": "warning",
                    "scope": "global_daily_budget",
                    "title": "Approaching global daily budget",
                    "message": f"Daily spending is at {pct:.1f}% of the ${billing['daily_budget_usd']:.2f} cap.",
                    "percent": round(pct, 1),
                }
            )

    if billing["monthly_budget_usd"] is not None and billing["monthly_budget_usd"] > 0:
        pct = (month_totals["cost_usd"] / float(billing["monthly_budget_usd"])) * 100.0
        if month_totals["cost_usd"] >= float(billing["monthly_budget_usd"]):
            alerts.append(
                {
                    "severity": "critical",
                    "scope": "global_monthly_budget",
                    "title": "Global monthly budget reached",
                    "message": f"Monthly spending ${month_totals['cost_usd']:.4f} has reached the ${billing['monthly_budget_usd']:.2f} monthly cap ({pct:.1f}%).",
                    "percent": round(pct, 1),
                }
            )
        elif month_totals["cost_usd"] >= float(billing["monthly_budget_usd"]) * threshold_ratio:
            alerts.append(
                {
                    "severity": "warning",
                    "scope": "global_monthly_budget",
                    "title": "Approaching global monthly budget",
                    "message": f"Monthly spending is at {pct:.1f}% of the ${billing['monthly_budget_usd']:.2f} cap.",
                    "percent": round(pct, 1),
                }
            )

    for lim_row in conn.execute("SELECT * FROM user_limits").fetchall():
        uid = lim_row["account_id"]
        email = acct_email_map.get(uid, {}).get("email", uid)
        if lim_row["daily_cost_limit_usd"] is not None and float(lim_row["daily_cost_limit_usd"]) > 0:
            u_day = get_usage_window_totals(owner_id=uid, window="day", conn=conn)
            cap = float(lim_row["daily_cost_limit_usd"])
            if u_day["cost_usd"] >= cap * threshold_ratio:
                pct = (u_day["cost_usd"] / cap) * 100.0
                alerts.append(
                    {
                        "severity": "critical" if u_day["cost_usd"] >= cap else "warning",
                        "scope": "user_daily_cost",
                        "account_id": uid,
                        "title": f"User daily cost alert: {email}",
                        "message": f"{email} spent ${u_day['cost_usd']:.4f} of ${cap:.2f} daily limit ({pct:.1f}%).",
                        "percent": round(pct, 1),
                    }
                )
        if lim_row["daily_token_limit"] is not None and int(lim_row["daily_token_limit"]) > 0:
            u_day = get_usage_window_totals(owner_id=uid, window="day", conn=conn)
            cap_t = int(lim_row["daily_token_limit"])
            if u_day["total_tokens"] >= cap_t * threshold_ratio:
                pct = (u_day["total_tokens"] / cap_t) * 100.0
                alerts.append(
                    {
                        "severity": "critical" if u_day["total_tokens"] >= cap_t else "warning",
                        "scope": "user_daily_tokens",
                        "account_id": uid,
                        "title": f"User daily token alert: {email}",
                        "message": f"{email} used {u_day['total_tokens']:,} of {cap_t:,} daily token limit ({pct:.1f}%).",
                        "percent": round(pct, 1),
                    }
                )

    audit_rows = conn.execute(
        """
        SELECT l.id, l.actor_id, l.action, l.target_id, l.details_json, l.created_at,
               COALESCE(a.email, l.actor_id) AS actor_email
        FROM admin_audit_logs l
        LEFT JOIN accounts a ON a.account_id = l.actor_id
        ORDER BY l.id DESC LIMIT 25
        """
    ).fetchall()
    audit_logs = [
        {
            "id": r["id"],
            "actor_id": r["actor_id"],
            "actor_email": r["actor_email"],
            "action": r["action"],
            "target_id": r["target_id"],
            "details": json.loads(r["details_json"] or "{}"),
            "created_at": r["created_at"],
        }
        for r in audit_rows
    ]

    priced_req_count = max(0, req_count - unpriced_reqs)
    avg_cost_usd = (total_cost_usd / priced_req_count) if priced_req_count else 0.0
    avg_cost_vnd = (total_cost_vnd / priced_req_count) if priced_req_count else 0.0
    options_where, options_params = _usage_filter(scope)
    filter_options = conn.execute(
        f"SELECT DISTINCT model, operation FROM usage_ledger u WHERE {options_where}", options_params
    ).fetchall()
    scoped_day = [r for r in ledger_rows if _iso_day(r["created_at"]) == today_str]
    scoped_month = [r for r in ledger_rows if today_str[:7] == _iso_day(r["created_at"])[:7]
                    and _iso_day(r["created_at"]) <= today_str]

    return {
        "consumption": {"scope": scope, "provider": configured_usage_provider(),
                        "models": list(dict.fromkeys(model_aliases.values())) if scope == "current" else sorted({r["model"] for r in filter_options}),
                        "operations": sorted({r["operation"] for r in filter_options}),
                        "model": model, "owner_id": owner_id, "operation": operation},
        "period": {
            "range": range,
            "date_from": start_d_str,
            "date_to": end_d_str,
            "days": len(all_days),
        },
        "users": {
            "total": total_users,
            "verified": verified_users,
            "unverified": unverified_users,
            "active_accounts": active_accounts,
            "suspended_accounts": suspended_accounts,
            "dau": len(dau_ids),
            "wau": len(wau_ids),
            "mau": len(mau_ids),
            "online_users": online_users,
            "active_sessions": active_sessions_total,
            "new_registrations_in_range": new_in_range,
            "new_registrations_today": new_today,
            "registration_methods": reg_methods,
            "growth_series": growth_series,
        },
        "tokens": {
            "total_input_tokens": total_in,
            "total_output_tokens": total_out,
            "total_cached_tokens": total_cached,
            "total_reasoning_tokens": total_reasoning,
            "total_tokens": total_in + total_out,
            "daily_tokens": sum(r["input_tokens"] + r["output_tokens"] for r in scoped_day),
            "weekly_tokens": week_tokens,
            "monthly_tokens": sum(r["input_tokens"] + r["output_tokens"] for r in scoped_month),
            "request_count": req_count,
            "success_count": success_count,
            "failed_count": failed_count,
            "error_rate_pct": round((failed_count / req_count) * 100.0, 2) if req_count else 0.0,
            "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
            "p95_latency_ms": _compute_p95(latencies),
            "provider_reported_requests": provider_reported_reqs,
            "estimated_usage_requests": estimated_usage_reqs,
            "by_model": model_list,
            "by_user": user_list[:20],
            "by_operation": summarize(by_operation),
            "by_role": summarize(by_role),
            "daily_series": daily_series,
        },
        "cost": {
            "usd_to_vnd_rate": rate,
            "total_cost_usd": round(total_cost_usd, 10),
            "total_cost_vnd": round(total_cost_vnd, 2),
            "daily_cost_usd": round(sum(r["cost_usd"] or 0 for r in scoped_day), 6),
            "daily_cost_vnd": round(sum(_effective_vnd(r["cost_usd"], r["cost_vnd"], rate) for r in scoped_day), 2),
            "monthly_cost_usd": round(sum(r["cost_usd"] or 0 for r in scoped_month), 6),
            "monthly_cost_vnd": round(sum(_effective_vnd(r["cost_usd"], r["cost_vnd"], rate) for r in scoped_month), 2),
            "avg_cost_per_request_usd": round(avg_cost_usd, 8),
            "avg_cost_per_request_vnd": round(avg_cost_vnd, 4),
            "priced_requests": priced_req_count,
            "unpriced_requests": unpriced_reqs,
            "estimated_cost_requests": estimated_cost_reqs,
            "provider_billed_requests": provider_billed_reqs,
            "pricing_disclaimer": (
                "Costs are estimated server-side from active pricing snapshots and may differ "
                "from actual provider invoices. Legacy unpriced runs are reported separately without fabricated rates."
            ),
            "billing": billing,
            "alerts": alerts,
        },
        "audit_logs": audit_logs,
        "viewer": {
            "account_id": admin["account_id"],
            "email": admin["email"],
            "role": admin["role"],
        },
    }


@router.get("/users")
async def admin_list_users(
    q: str = Query(default=""),
    role: str = Query(default="all"),
    status_filter: str = Query(default="all", alias="status"),
    verified: str = Query(default="all"),
    method: str = Query(default="all"),
    sort: str = Query(default="created_desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    conn = get_connection()
    items = _fetch_users_rows(
        conn,
        q=q,
        role=role,
        status_filter=status_filter,
        verified=verified,
        method=method,
        sort=sort,
    )
    total = len(items)
    offset = (page - 1) * page_size
    return {
        "items": items[offset : offset + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/users/{account_id}")
async def admin_get_user(
    account_id: str,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    conn = get_connection()
    matches = _fetch_users_rows(conn, q=account_id)
    target = next((u for u in matches if u["account_id"] == account_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Account not found.")
    billing = get_billing_settings(conn)
    rate = float(billing["usd_to_vnd_rate"])
    from backend.app.telemetry.admin_reporting import admin_usage_rows, admin_usage_window
    recent = list(admin_usage_rows(conn, f"""
        SELECT u.*, {KNOWN_COST_SQL} known_cost,h.status hold_status
        FROM usage_ledger u LEFT JOIN credit_holds h ON h.hold_id=u.billing_attempt_id
        WHERE u.owner_id=? ORDER BY u.id DESC LIMIT 50
        """, (account_id,)))
    return {
        "user": target,
        "today_usage": admin_usage_window(account_id,"day",conn),
        "month_usage": admin_usage_window(account_id,"month",conn),
        "remaining_quotas": get_remaining_quotas(account_id),
        "recent_requests": [
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "request_id": r["request_id"],
                "operation": r["operation"],
                "provider": r["provider"],
                "model": r["model"],
                "input_tokens": int(r["input_tokens"] or 0),
                "output_tokens": int(r["output_tokens"] or 0),
                "cached_tokens": int(r["cached_tokens"] or 0),
                "reasoning_tokens": int(r["reasoning_tokens"] or 0),
                "total_tokens": int(r["input_tokens"] or 0) + int(r["output_tokens"] or 0),
                "latency_ms": float(r["latency_ms"] or 0.0),
                "cost_usd": float(r["cost_usd"]) if r["cost_usd"] is not None else None,
                "cost_vnd": _effective_vnd(r["cost_usd"], r["cost_vnd"], rate) if r["cost_usd"] is not None else None,
                "usage_is_estimated": bool(r["usage_is_estimated"]),
                "cost_is_estimated": bool(r["cost_is_estimated"]),
                "status": r["status"],
                "error_type": r["error_type"],
                "created_at": r["created_at"],
            }
            for r in recent
        ],
    }


@router.patch("/users/{account_id}/status")
async def admin_update_user_status(
    account_id: str,
    body: AccountStatusUpdate,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    if account_id == admin["account_id"] and not body.is_active:
        raise HTTPException(status_code=400, detail="You cannot suspend your own account.")

    with transaction() as conn:
        target = fetch_account(conn, account_id=account_id)
        if not target:
            raise HTTPException(status_code=404, detail="Account not found.")
        if target["role"] == "super_admin" and admin["role"] != "super_admin":
            raise HTTPException(status_code=403, detail="Only a Super Admin can modify another Super Admin.")
        if target["role"] == "super_admin" and not body.is_active:
            other_active_supers = conn.execute(
                "SELECT COUNT(*) FROM account_governance WHERE role='super_admin' AND is_active=1 AND account_id!=?",
                (account_id,),
            ).fetchone()[0]
            if int(other_active_supers) < 1:
                raise HTTPException(status_code=400, detail="Cannot suspend the last active Super Admin.")

        ensure_governance(conn, account_id, is_active=1 if body.is_active else 0)
        if not body.is_active:
            revoke_sessions(conn, account_id)
        _audit(
            conn,
            admin["account_id"],
            "suspend_account" if not body.is_active else "reactivate_account",
            account_id,
            {"email": target["email"], "is_active": body.is_active, "reason": body.reason},
        )
    return {"account_id": account_id, "is_active": body.is_active}


@router.patch("/users/{account_id}/role")
async def admin_update_user_role(
    account_id: str,
    body: AccountRoleUpdate,
    admin: Dict[str, Any] = Depends(require_super_admin),
) -> Dict[str, Any]:
    if account_id == admin["account_id"]:
        raise HTTPException(status_code=400, detail="You cannot change your own administrator role.")

    with transaction() as conn:
        target = fetch_account(conn, account_id=account_id)
        if not target:
            raise HTTPException(status_code=404, detail="Account not found.")
        if target["role"] == "super_admin" and body.role != "super_admin":
            other_active_supers = conn.execute(
                "SELECT COUNT(*) FROM account_governance WHERE role='super_admin' AND is_active=1 AND account_id!=?",
                (account_id,),
            ).fetchone()[0]
            if int(other_active_supers) < 1:
                raise HTTPException(status_code=400, detail="Cannot demote the last active Super Admin.")
        ensure_governance(conn, account_id, role=body.role)
        _audit(
            conn,
            admin["account_id"],
            "update_user_role",
            account_id,
            {"email": target["email"], "previous_role": target["role"], "new_role": body.role},
        )
    return {"account_id": account_id, "role": body.role}


@router.patch("/users/{account_id}/profile")
async def admin_update_user_profile(
    account_id: str,
    body: AccountProfileUpdate,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    with transaction() as conn:
        target = fetch_account(conn, account_id=account_id)
        if not target:
            raise HTTPException(status_code=404, detail="Account not found.")
        acct_cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
        if "username" not in acct_cols:
            conn.execute("ALTER TABLE accounts ADD COLUMN username TEXT NOT NULL DEFAULT ''")
        if body.username:
            conflict = conn.execute(
                "SELECT account_id FROM accounts WHERE LOWER(username)=LOWER(?) AND account_id!=?",
                (body.username, account_id),
            ).fetchone()
            if conflict:
                raise HTTPException(status_code=409, detail=f"Username '@{body.username}' is already taken.")
        conn.execute(
            "UPDATE accounts SET full_name=?, username=? WHERE account_id=?",
            (body.full_name, body.username, account_id),
        )
        _audit(
            conn,
            admin["account_id"],
            "update_user_profile",
            account_id,
            {"email": target["email"], "full_name": body.full_name, "username": body.username},
        )
    return {"account_id": account_id, "full_name": body.full_name, "username": body.username}


@router.put("/users/{account_id}/limits")
async def admin_update_user_limits(
    account_id: str,
    body: UserLimitsUpdate,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    with transaction() as conn:
        target = fetch_account(conn, account_id=account_id)
        if not target:
            raise HTTPException(status_code=404, detail="Account not found.")
        conn.execute(
            """
            INSERT INTO user_limits (
                account_id, daily_agent_turns_limit, daily_new_indexes_limit,
                daily_semantic_retrievals_limit, daily_token_limit, monthly_token_limit,
                daily_cost_limit_usd, monthly_cost_limit_usd, updated_at, updated_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account_id) DO UPDATE SET
                daily_agent_turns_limit = excluded.daily_agent_turns_limit,
                daily_new_indexes_limit = excluded.daily_new_indexes_limit,
                daily_semantic_retrievals_limit = excluded.daily_semantic_retrievals_limit,
                daily_token_limit = excluded.daily_token_limit,
                monthly_token_limit = excluded.monthly_token_limit,
                daily_cost_limit_usd = excluded.daily_cost_limit_usd,
                monthly_cost_limit_usd = excluded.monthly_cost_limit_usd,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (
                account_id,
                body.daily_agent_turns_limit,
                body.daily_new_indexes_limit,
                body.daily_semantic_retrievals_limit,
                body.daily_token_limit,
                body.monthly_token_limit,
                body.daily_cost_limit_usd,
                body.monthly_cost_limit_usd,
                now,
                admin["account_id"],
            ),
        )
        _audit(
            conn,
            admin["account_id"],
            "update_user_limits",
            account_id,
            {"email": target["email"], **body.model_dump()},
        )
        updated = get_user_limits(account_id, conn=conn)
    return {"account_id": account_id, "limits": updated}


def _query_requests(
    conn,
    *,
    scope: str = "current",
    operation: str = "all",
    q: str = "",
    owner_id: Optional[str] = None,
    model: str = "all",
    status_filter: str = "all",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    billing = get_billing_settings(conn)
    rate = float(billing["usd_to_vnd_rate"])
    usage_where, usage_params = _usage_filter(scope, model, owner_id, operation)
    from backend.app.telemetry.admin_reporting import admin_usage_rows
    rows = list(admin_usage_rows(conn, f"""
        SELECT u.*, {KNOWN_COST_SQL} known_cost,h.status hold_status,
               COALESCE(a.email,u.owner_id) email,COALESCE(a.full_name,'') full_name
        FROM usage_ledger u LEFT JOIN accounts a ON a.account_id=u.owner_id
        LEFT JOIN credit_holds h ON h.hold_id=u.billing_attempt_id
        WHERE {usage_where} ORDER BY u.id DESC
        """, usage_params))

    needle = q.strip().lower()
    results: List[Dict[str, Any]] = []
    for r in rows:
        c_day = _iso_day(r["created_at"])
        if date_from and c_day < date_from:
            continue
        if date_to and c_day > date_to:
            continue
        st = r["status"] or ""
        if status_filter == "success" and st not in _SUCCESS_STATUSES:
            continue
        if status_filter == "failed" and st in _SUCCESS_STATUSES:
            continue
        if status_filter == "estimated" and not r["usage_is_estimated"]:
            continue
        if needle:
            hay = f"{r['email']} {r['model']} {r['request_id'] or ''} {r['run_id'] or ''} {r['operation']}".lower()
            if needle not in hay:
                continue

        c_usd = float(r["cost_usd"]) if r["cost_usd"] is not None else None
        results.append(
            {
                "id": r["id"],
                "owner_id": r["owner_id"],
                "email": r["email"],
                "full_name": r["full_name"],
                "run_id": r["run_id"],
                "request_id": r["request_id"],
                "operation": r["operation"],
                "provider": r["provider"],
                "model": r["model"],
                "input_tokens": int(r["input_tokens"] or 0),
                "output_tokens": int(r["output_tokens"] or 0),
                "cached_tokens": int(r["cached_tokens"] or 0),
                "reasoning_tokens": int(r["reasoning_tokens"] or 0),
                "total_tokens": int(r["input_tokens"] or 0) + int(r["output_tokens"] or 0),
                "latency_ms": float(r["latency_ms"] or 0.0),
                "cost_usd": round(c_usd, 8) if c_usd is not None else None,
                "cost_vnd": round(_effective_vnd(c_usd, r["cost_vnd"], rate), 2) if c_usd is not None else None,
                "usd_to_vnd_rate": float(r["usd_to_vnd_rate"]) if r["usd_to_vnd_rate"] is not None else None,
                "pricing_snapshot_id": r["pricing_snapshot_id"],
                "usage_is_estimated": bool(r["usage_is_estimated"]),
                "cost_is_estimated": bool(r["cost_is_estimated"]),
                "status": st,
                "error_type": r["error_type"],
                "created_at": r["created_at"],
            }
        )
        if limit is not None and len(results) >= limit:
            break
    return results


@router.get("/requests")
async def admin_list_requests(
    scope: Literal["current", "all"] = Query(default="current"),
    operation: str = Query(default="all"),
    q: str = Query(default=""),
    owner_id: Optional[str] = Query(default=None),
    model: str = Query(default="all"),
    status_filter: str = Query(default="all", alias="status"),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    conn = get_connection()
    items = _query_requests(
        conn,
        scope=scope,
        operation=operation,
        q=q,
        owner_id=owner_id,
        model=model,
        status_filter=status_filter,
        date_from=date_from,
        date_to=date_to,
    )
    total = len(items)
    offset = (page - 1) * page_size
    return {
        "items": items[offset : offset + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/export/requests.csv")
async def admin_export_requests_csv(
    scope: Literal["current", "all"] = Query(default="current"),
    operation: str = Query(default="all"),
    q: str = Query(default=""),
    owner_id: Optional[str] = Query(default=None),
    model: str = Query(default="all"),
    status_filter: str = Query(default="all", alias="status"),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Response:
    conn = get_connection()
    items = _query_requests(
        conn,
        scope=scope,
        operation=operation,
        q=q,
        owner_id=owner_id,
        model=model,
        status_filter=status_filter,
        date_from=date_from,
        date_to=date_to,
        limit=10000,
    )
    headers = [
        "id",
        "created_at",
        "owner_id",
        "email",
        "request_id",
        "run_id",
        "operation",
        "provider",
        "model",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "reasoning_tokens",
        "total_tokens",
        "latency_ms",
        "cost_usd",
        "cost_vnd",
        "usage_is_estimated",
        "cost_is_estimated",
        "pricing_snapshot_id",
        "status",
        "error_type",
    ]
    rows = [[item.get(h) for h in headers] for item in items]
    return _csv_response("semagist_ai_requests.csv", headers, rows)


@router.get("/export/users.csv")
async def admin_export_users_csv(
    q: str = Query(default=""),
    role: str = Query(default="all"),
    status_filter: str = Query(default="all", alias="status"),
    verified: str = Query(default="all"),
    method: str = Query(default="all"),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Response:
    conn = get_connection()
    items = _fetch_users_rows(
        conn,
        q=q,
        role=role,
        status_filter=status_filter,
        verified=verified,
        method=method,
    )
    headers = [
        "account_id",
        "email",
        "full_name",
        "role",
        "is_active",
        "verified",
        "registration_method",
        "created_at",
        "last_active_at",
        "active_sessions",
        "request_count",
        "failed_count",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "total_tokens",
        "cost_usd",
        "cost_vnd",
    ]
    rows = [[item.get(h) for h in headers] for item in items]
    return _csv_response("semagist_users.csv", headers, rows)


@router.get("/pricing")
async def admin_get_pricing(admin: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    return list_pricing_snapshots()


@router.post("/pricing")
async def admin_create_pricing(
    body: PricingSnapshotCreate,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    snapshot = create_pricing_snapshot(
        admin["account_id"],
        provider=body.provider,
        model=body.model,
        input_usd_per_1m=body.input_usd_per_1m,
        output_usd_per_1m=body.output_usd_per_1m,
        cached_input_usd_per_1m=body.cached_input_usd_per_1m,
        reasoning_usd_per_1m=body.reasoning_usd_per_1m,
        aliases=body.aliases,
        pricing_source=body.pricing_source,
        notes=body.notes,
    )
    return {"snapshot": snapshot, "catalog": list_pricing_snapshots()}


@router.post("/pricing/sync")
async def admin_sync_pricing(
    body: Optional[SyncPricingBody] = None,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    apply_changes = bool(body.apply) if body else False
    try:
        live_models = await fetch_live_model_rates()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Unable to fetch live provider pricing: {exc}") from exc

    updated_models: List[str] = []
    if apply_changes:
        for entry in live_models:
            current = get_active_pricing_snapshot(entry["model"], provider="default")
            in_rate = float(entry["input_usd_per_1m"])
            out_rate = float(entry["output_usd_per_1m"])
            if current and abs(current["input_usd_per_1m"] - in_rate) < 1e-9 and abs(current["output_usd_per_1m"] - out_rate) < 1e-9:
                continue
            cached_per_1m = entry.get("cached_input_usd_per_1m")
            if cached_per_1m is None and current:
                cached_per_1m = current["cached_input_usd_per_1m"]
            create_pricing_snapshot(
                admin["account_id"],
                provider="default",
                model=entry["model"],
                input_usd_per_1m=in_rate,
                output_usd_per_1m=out_rate,
                cached_input_usd_per_1m=cached_per_1m,
                reasoning_usd_per_1m=current["reasoning_usd_per_1m"] if current else None,
                pricing_source="provider_live_sync",
                notes="Synced from configured /v1/models endpoint.",
            )
            updated_models.append(entry["model"])

    return {
        "live_models": live_models,
        "applied": apply_changes,
        "updated_models": updated_models,
        "catalog": list_pricing_snapshots(),
    }


@router.get("/feedback")
def admin_list_feedback(
    vote: str = Query("all"), q: str = Query("", max_length=300), answer_only: bool = False,
    range: str = Query("all"), date_from: Optional[str] = None, date_to: Optional[str] = None,
    timezone: str = Query("UTC", max_length=80), model: str = Query("all", max_length=150),
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """SQL pagination without a hidden 2,000-row cap; current votes deduplicated."""
    from backend.app.telemetry.admin_reporting import period_bounds
    conn=get_connection()
    try:
        _,_,_,begin,finish=period_bounds(range,date_from,date_to,timezone,conn)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc
    params=[datetime.fromisoformat(begin).timestamp(),datetime.fromisoformat(finish).timestamp()]
    where="COALESCE(f.updated_at,f.created_at)>=? AND COALESCE(f.updated_at,f.created_at)<?"
    if answer_only:
        where+=" AND f.run_id IS NOT NULL"
    if q.strip():
        where+=" AND LOWER(COALESCE(a.email,'')||' '||COALESCE(a.full_name,'')||' '||COALESCE(p.title,'')||' '||COALESCE(p.arxiv_id,'')||' '||COALESCE(r.question,'')||' '||COALESCE(r.answer_blocks,'')||' '||f.comment||' '||COALESCE(f.run_id,'')) LIKE ?"
        params.append('%'+q.strip().lower()+'%')
    if model!='all':
        where+=" AND COALESCE(r.serving_model,x.model,'unknown')=?";params.append(model)
    base=f"""WITH items AS (
        SELECT f.id,f.owner_id,f.run_id,f.rating,f.comment,f.created_at,COALESCE(f.updated_at,f.created_at) updated_at,
            CASE WHEN f.vote IN ('like','dislike') THEN f.vote WHEN f.rating>=4 THEN 'like' WHEN f.rating<=2 THEN 'dislike' END vote,
            COALESCE(a.email,f.owner_id) email,COALESCE(a.full_name,'') full_name,
            r.paper_id,r.question,r.answer_blocks,COALESCE(p.title,'') paper_title,COALESCE(p.arxiv_id,'') arxiv_id,
            COALESCE(r.serving_model,x.model,'unknown') model
        FROM user_feedback f LEFT JOIN accounts a ON a.account_id=f.owner_id
        LEFT JOIN runs r ON r.run_id=f.run_id LEFT JOIN papers p ON p.paper_id=r.paper_id
        LEFT JOIN admin_metric_facts x ON x.kind='question' AND x.fact_id=f.run_id
        WHERE {where} AND (f.run_id IS NULL OR NOT EXISTS (
            SELECT 1 FROM user_feedback n WHERE n.owner_id=f.owner_id AND n.run_id=f.run_id
            AND (COALESCE(n.updated_at,n.created_at)>COALESCE(f.updated_at,f.created_at)
             OR (COALESCE(n.updated_at,n.created_at)=COALESCE(f.updated_at,f.created_at) AND n.id>f.id)))))"""
    summary=conn.execute(base+" SELECT COUNT(*) total, SUM(vote='like') likes,SUM(vote='dislike') dislikes,COUNT(DISTINCT CASE WHEN vote IN ('like','dislike') THEN owner_id END) voters FROM items",params).fetchone()
    vote_clause=" WHERE vote=?" if vote in ('like','dislike') else ''
    voted_params=params+([vote] if vote_clause else [])
    total=conn.execute(base+' SELECT COUNT(*) FROM items'+vote_clause,voted_params).fetchone()[0]
    rows=conn.execute(base+' SELECT * FROM items'+vote_clause+' ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?',voted_params+[limit,offset]).fetchall()
    result=[]
    for row in rows:
        item=dict(row);raw=item.pop('answer_blocks');preview=''
        if raw:
            try:
                blocks=json.loads(raw)
                if isinstance(blocks,list):preview=' '.join(str(b.get('text') or '') for b in blocks if isinstance(b,dict))[:280]
            except (ValueError,TypeError):pass
        item['answer_preview']=preview;item['question']=item['question'] or '';result.append(item)
    likes,dislikes=int(summary['likes'] or 0),int(summary['dislikes'] or 0)
    return {'summary':{'total':summary['total'],'likes':likes,'dislikes':dislikes,
            'like_rate_pct':round(likes/(likes+dislikes)*100,1) if likes+dislikes else 0,
            'total_users':conn.execute('SELECT COUNT(*) FROM accounts').fetchone()[0],'voted_users':summary['voters']},
            'total':total,'limit':limit,'offset':offset,'items':result}


@router.get("/reviews")
def admin_list_reviews(
    star: Optional[int] = Query(None, ge=1, le=5),
    has_comment: bool = False,
    q: str = Query("", max_length=300),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Shopee-style per-user account reviews (1 canonical review per user, 1-5 stars + comment)."""
    conn = get_connection()
    cte = """WITH canonical_reviews AS (
        SELECT
            f.id,
            f.owner_id,
            f.rating,
            COALESCE(f.comment, '') AS comment,
            f.created_at,
            COALESCE(f.updated_at, f.created_at) AS updated_at,
            COALESCE(a.email, f.owner_id) AS email,
            COALESCE(a.full_name, '') AS full_name
        FROM user_feedback f
        LEFT JOIN accounts a ON a.account_id = f.owner_id
        WHERE f.run_id IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM user_feedback n
              WHERE n.owner_id = f.owner_id
                AND n.run_id IS NULL
                AND n.id < f.id
          )
    )"""
    summary_row = conn.execute(
        cte
        + """
        SELECT
            COUNT(*) AS total_reviews,
            AVG(CAST(rating AS REAL)) AS average_rating,
            SUM(CASE WHEN TRIM(comment) != '' THEN 1 ELSE 0 END) AS with_comment_count,
            SUM(CASE WHEN rating = 5 THEN 1 ELSE 0 END) AS star_5,
            SUM(CASE WHEN rating = 4 THEN 1 ELSE 0 END) AS star_4,
            SUM(CASE WHEN rating = 3 THEN 1 ELSE 0 END) AS star_3,
            SUM(CASE WHEN rating = 2 THEN 1 ELSE 0 END) AS star_2,
            SUM(CASE WHEN rating = 1 THEN 1 ELSE 0 END) AS star_1
        FROM canonical_reviews
        """
    ).fetchone()

    clauses: List[str] = []
    params: List[Any] = []
    if star is not None:
        clauses.append("rating = ?")
        params.append(star)
    if has_comment:
        clauses.append("TRIM(comment) != ''")
    if q.strip():
        clauses.append("LOWER(email || ' ' || full_name || ' ' || comment) LIKE ?")
        params.append("%" + q.strip().lower() + "%")

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    filtered_total = int(
        conn.execute(cte + " SELECT COUNT(*) FROM canonical_reviews" + where_sql, params).fetchone()[0]
    )
    order_sql = "ORDER BY created_at DESC, id DESC" if star is not None else "ORDER BY rating DESC, created_at DESC, id DESC"
    rows = conn.execute(
        cte + f" SELECT * FROM canonical_reviews{where_sql} {order_sql} LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()

    total_reviews = int(summary_row["total_reviews"] or 0)
    avg_raw = summary_row["average_rating"]
    return {
        "summary": {
            "average_rating": round(float(avg_raw), 2) if total_reviews and avg_raw is not None else 0.0,
            "total_reviews": total_reviews,
            "with_comment_count": int(summary_row["with_comment_count"] or 0),
            "star_counts": {
                "5": int(summary_row["star_5"] or 0),
                "4": int(summary_row["star_4"] or 0),
                "3": int(summary_row["star_3"] or 0),
                "2": int(summary_row["star_2"] or 0),
                "1": int(summary_row["star_1"] or 0),
            },
        },
        "total": filtered_total,
        "limit": limit,
        "offset": offset,
        "items": [dict(r) for r in rows],
    }


@router.put("/budget")
async def admin_update_budget(
    body: BudgetUpdate,
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    billing = update_billing_settings(
        admin["account_id"],
        usd_to_vnd_rate=body.usd_to_vnd_rate,
        daily_budget_usd=body.daily_budget_usd,
        monthly_budget_usd=body.monthly_budget_usd,
        alert_threshold_pct=body.alert_threshold_pct,
        enforce_hard_cap=body.enforce_hard_cap,
    )
    return {"billing": billing}


@router.get('/insights')
def admin_insights(
    range: str = Query('30d'), date_from: Optional[str] = None, date_to: Optional[str] = None,
    timezone: str = Query('UTC', max_length=80), model: str = Query('all', max_length=150),
    provider: str = Query('all', max_length=60), operation: str = Query('all', max_length=100),
    owner_id: str = Query('', max_length=150), refresh: bool = False,
    admin: Dict[str, Any] = Depends(require_admin),
):
    from backend.app.telemetry.admin_reporting import build_report
    try:
        return build_report(range,date_from,date_to,timezone,model,provider,operation,owner_id,refresh)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc


@router.get('/records')
def admin_records(limit: int = Query(100,ge=1,le=500), offset: int = Query(0,ge=0),
                  admin: Dict[str, Any] = Depends(require_admin)):
    from backend.app.telemetry.admin_reporting import records
    return records(limit=limit,offset=offset)


@router.get('/cost-reference')
def admin_cost_reference(admin: Dict[str, Any] = Depends(require_admin)):
    from backend.app.telemetry.admin_reporting import model_catalog
    from backend.app.telemetry.cost_reference import VERSION
    return {'version':VERSION, 'rates':[dict(r) for r in get_connection().execute('SELECT * FROM admin_cost_rates ORDER BY effective_from DESC,model')],
            'catalog':model_catalog(get_connection()),'billing_unchanged':True,
            'semantics':'Cached input is included in input; reasoning is included in output. Retrieval uses provider-reported billable input, otherwise the estimate is flagged.',
            'source':'Operator-supplied tariff; not provider invoice confirmation.'}


@router.get('/export/report.{format}')
def admin_export_report(
    format: Literal['csv','json'], range: str = Query('30d'), date_from: Optional[str] = None, date_to: Optional[str] = None,
    timezone: str = Query('UTC',max_length=80), model: str = Query('all',max_length=150), provider: str = Query('all',max_length=60),
    operation: str = Query('all',max_length=100), owner_id: str = Query('',max_length=150),
    admin: Dict[str, Any] = Depends(require_admin),
):
    from backend.app.telemetry.admin_reporting import build_report
    try:
        report=build_report(range,date_from,date_to,timezone,model,provider,operation,owner_id)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc
    if format=='json':
        return Response(json.dumps(report,ensure_ascii=False),media_type='application/json',headers={
            'Content-Disposition':'attachment; filename="semagist-report.json"','Cache-Control':'no-store'})
    # One flattened schema includes definitions, units, scope and completeness; same report as cards.
    output=[]
    def flatten(value,path=''):
        if isinstance(value,dict):
            for k,v in value.items():flatten(v,f'{path}.{k}' if path else k)
        elif isinstance(value,list):
            for i,v in enumerate(value):flatten(v,f'{path}[{i}]')
        else:output.append([path,'N/A' if value is None else value])
    flatten(report)
    return _csv_response('semagist-report.csv',['metric','value'],output)


@router.get('/export/records.{format}')
def admin_export_records(format: Literal['csv','json'], admin: Dict[str, Any] = Depends(require_admin)):
    from backend.app.telemetry.admin_reporting import records
    data=records(limit=500)
    # Export the entire persisted aggregate history, not the paginated screen.
    data['snapshots']=[{**dict(r),'metrics':json.loads(r['metrics_json']),'completeness':json.loads(r['completeness_json'])}
                       for r in get_connection().execute('SELECT * FROM admin_metric_snapshots ORDER BY period_start,period_kind')]
    if format=='json':
        return Response(json.dumps(data,ensure_ascii=False),media_type='application/json',headers={
            'Content-Disposition':'attachment; filename="semagist-records.json"','Cache-Control':'no-store'})
    rows=[[r['period_kind'],r['period_start'],r['definition_version'],json.dumps(r['metrics']),json.dumps(r['completeness']),r['observed_at']] for r in data['snapshots']]
    rows += [['milestone',r['achieved_at'],r['definition_version'],json.dumps({'metric':r['metric'],'threshold':r['threshold']}),r['completeness'],r['achieved_at']] for r in data['milestones']]
    rows += [['record',key,data['definition_version'],json.dumps(value),json.dumps(data['limitations']),''] for key,value in data['records'].items()]
    rows += [['definition',key,data['definition_version'],value,'',''] for key,value in data['definitions'].items()]
    return _csv_response('semagist-records.csv',['period_kind','period_start','definition_version','metrics','completeness','observed_at'],rows)


@router.get('/users/{account_id}/activity')
def admin_user_activity(
    account_id: str, range: str = Query('30d'), date_from: Optional[str] = None,
    date_to: Optional[str] = None, timezone: str = Query('UTC',max_length=80),
    view: Literal['research','requests'] = 'research', run_id: Optional[str] = Query(None,max_length=150),
    q: str = Query('',max_length=200), limit: int = Query(20,ge=1,le=100), offset: int = Query(0,ge=0),
    admin: Dict[str, Any] = Depends(require_admin),
):
    """Trace existing account research and physical calls without copying content."""
    from decimal import Decimal
    from backend.app.telemetry.admin_reporting import period_bounds, admin_usage_rows, build_report
    conn=get_connection()
    if not conn.execute('SELECT 1 FROM accounts WHERE account_id=?',(account_id,)).fetchone():
        raise HTTPException(404,'Account not found.')
    try:
        _,_,_,begin,finish=period_bounds(range,date_from,date_to,timezone,conn)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc
    report=build_report(range,date_from,date_to,timezone,owner_id=account_id)
    summary={'questions':report['research']['questions'],'requests':report['usage']['requests'],
             'tokens':report['usage']['tokens'],'cost_usd':report['finance']['estimated_api_cost_usd'],
             'unknown_cost_requests':report['finance']['unknown_cost_requests']}
    if view=='requests':
        where='u.owner_id=? AND u.created_at>=? AND u.created_at<?'
        params=[account_id,begin,finish]
        if run_id:
            # A run trace includes the complete run, even across a reporting-day boundary.
            where='u.owner_id=? AND u.run_id=?';params=[account_id,run_id]
        if q.strip():
            where+=" AND LOWER(u.operation||' '||u.model||' '||COALESCE(u.run_id,'')) LIKE ?"
            params.append('%'+q.strip().lower()+'%')
        total=conn.execute('SELECT COUNT(*) FROM usage_ledger u WHERE '+where,params).fetchone()[0]
        items=list(admin_usage_rows(conn,f'''SELECT u.*, {KNOWN_COST_SQL} known_cost,h.status hold_status
            FROM usage_ledger u LEFT JOIN credit_holds h ON h.hold_id=u.billing_attempt_id WHERE {where}
            ORDER BY u.created_at DESC,u.id DESC LIMIT ? OFFSET ?''',params+[limit,offset]))
        items=[{key:row[key] for key in ('id','run_id','request_id','operation','provider','model',
            'input_tokens','output_tokens','cached_tokens','reasoning_tokens','latency_ms','status',
            'error_type','usage_is_estimated','admin_returned_model','admin_cost_source','cost_usd','created_at')} for row in items]
    else:
        where="f.owner_id=? AND f.kind='question' AND f.created_at>=? AND f.created_at<?"
        params=[account_id,begin,finish]
        if q.strip():
            where+=" AND LOWER(COALESCE(r.question,'')||' '||COALESCE(p.title,'')||' '||f.fact_id) LIKE ?"
            params.append('%'+q.strip().lower()+'%')
        joins=''' FROM admin_metric_facts f LEFT JOIN runs r ON r.run_id=f.fact_id AND r.owner_id=f.owner_id
            LEFT JOIN papers p ON p.paper_id=r.paper_id'''
        total=conn.execute('SELECT COUNT(*)'+joins+' WHERE '+where,params).fetchone()[0]
        items=[dict(row) for row in conn.execute('''SELECT f.fact_id run_id, f.created_at,
            COALESCE(r.question,'') question,COALESCE(p.title,'') paper_title,f.paper_key,
            COALESCE(r.chat_id,f.detail) chat_id,COALESCE(r.status,f.status) status,
            COALESCE(r.serving_model,f.model) model,r.error_message'''+joins+' WHERE '+where+
            ' ORDER BY f.created_at DESC,f.fact_id DESC LIMIT ? OFFSET ?',params+[limit,offset])]
        ids=[item['run_id'] for item in items]
        metrics={run:{'requests':0,'tokens':0,'cost':Decimal(0),'unknown_cost_requests':0} for run in ids}
        if ids:
            rows=admin_usage_rows(conn,f'''SELECT u.*, {KNOWN_COST_SQL} known_cost,h.status hold_status
                FROM usage_ledger u LEFT JOIN credit_holds h ON h.hold_id=u.billing_attempt_id
                WHERE u.owner_id=? AND u.run_id IN ({','.join('?' for _ in ids)})''',[account_id]+ids)
            for row in rows:
                metric=metrics[row['run_id']]
                metric['requests']+=1
                metric['tokens']+=max(0,row['input_tokens'] or 0)+max(0,row['output_tokens'] or 0)
                if row['cost_usd'] is None:metric['unknown_cost_requests']+=1
                else:metric['cost']+=Decimal(str(row['cost_usd']))
        for item in items:
            metric=metrics[item['run_id']]
            item.update({key:value for key,value in metric.items() if key!='cost'})
            item['cost_usd']=None if metric['requests'] and metric['requests']==metric['unknown_cost_requests'] else float(metric['cost'])
    return {'summary':summary,'items':items,'total':total,'offset':offset,'limit':limit,'view':view,
            'period':report['period']}
