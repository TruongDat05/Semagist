"""Enforce Semagist input caps, per-user quotas, token limits, and global budget caps."""

from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Optional
from fastapi import HTTPException, status

from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction


def get_current_date_str() -> str:
    """Return the current UTC date in YYYY-MM-DD format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def get_user_limits(owner_id: str, conn=None) -> Dict[str, Any]:
    """Return per-user limit overrides (None entries inherit global defaults)."""
    db = conn or get_connection()
    row = db.execute("SELECT * FROM user_limits WHERE account_id = ?", (owner_id,)).fetchone()
    if not row:
        return {
            "daily_agent_turns_limit": None,
            "daily_new_indexes_limit": None,
            "daily_semantic_retrievals_limit": None,
            "daily_token_limit": None,
            "monthly_token_limit": None,
            "daily_cost_limit_usd": None,
            "monthly_cost_limit_usd": None,
        }
    return {
        "daily_agent_turns_limit": row["daily_agent_turns_limit"],
        "daily_new_indexes_limit": row["daily_new_indexes_limit"],
        "daily_semantic_retrievals_limit": row["daily_semantic_retrievals_limit"],
        "daily_token_limit": row["daily_token_limit"],
        "monthly_token_limit": row["monthly_token_limit"],
        "daily_cost_limit_usd": float(row["daily_cost_limit_usd"]) if row["daily_cost_limit_usd"] is not None else None,
        "monthly_cost_limit_usd": float(row["monthly_cost_limit_usd"]) if row["monthly_cost_limit_usd"] is not None else None,
    }


def _effective_daily_quota_limits(owner_id: str, conn=None) -> Dict[str, int]:
    settings = get_settings()
    overrides = get_user_limits(owner_id, conn=conn)
    return {
        "new_indexes": overrides["daily_new_indexes_limit"] if overrides["daily_new_indexes_limit"] is not None else settings.quotas.daily_new_indexes,
        "agent_turns": overrides["daily_agent_turns_limit"] if overrides["daily_agent_turns_limit"] is not None else settings.quotas.daily_agent_turns,
        "semantic_retrievals": overrides["daily_semantic_retrievals_limit"] if overrides["daily_semantic_retrievals_limit"] is not None else settings.quotas.daily_semantic_retrievals,
    }


def get_remaining_quotas(owner_id: str, db_path: str = None) -> Dict[str, Optional[int]]:
    """Return remaining quotas for the owner for today."""
    from backend.app.credits import is_admin_owner
    date_str = get_current_date_str()
    conn = get_connection(db_path)
    if is_admin_owner(owner_id, conn=conn):
        return {"new_indexes": None, "agent_turns": None, "semantic_retrievals": None}
    limits_map = _effective_daily_quota_limits(owner_id, conn=conn)

    cursor = conn.execute(
        "SELECT new_indexes, agent_turns, semantic_retrievals FROM quotas WHERE owner_id = ? AND date = ?",
        (owner_id, date_str),
    )
    row = cursor.fetchone()

    return {
        key: None if limit == -1 else max(0, limit - (row[key] if row else 0))
        for key, limit in limits_map.items()
    }


def reserve_quota(owner_id: str, quota_key: str, db_path: str = None) -> bool:
    """Atomically check and increment quota usage. Return True if reserved, False if exhausted."""
    from backend.app.credits import is_admin_owner
    date_str = get_current_date_str()
    with transaction(db_path) as conn:
        if is_admin_owner(owner_id, conn=conn):
            return True
        limits_map = _effective_daily_quota_limits(owner_id, conn=conn)
        max_allowed = limits_map.get(quota_key)
        if max_allowed is None:
            raise ValueError(f"Unknown quota key: {quota_key}")

        cursor = conn.execute(
            "SELECT new_indexes, agent_turns, semantic_retrievals FROM quotas WHERE owner_id = ? AND date = ?",
            (owner_id, date_str),
        )
        row = cursor.fetchone()
        current_used = row[quota_key] if row else 0
        if max_allowed != -1 and current_used >= max_allowed:
            return False

        if row is None:
            conn.execute(
                f"INSERT INTO quotas (owner_id, date, {quota_key}) VALUES (?, ?, 1)",
                (owner_id, date_str),
            )
        else:
            conn.execute(
                f"UPDATE quotas SET {quota_key} = {quota_key} + 1 WHERE owner_id = ? AND date = ?",
                (owner_id, date_str),
            )
        return True


def check_budget_or_raise(owner_id: str, db_path: str = None) -> None:
    """Enforce server-side per-user and global token/cost limits before AI execution."""
    from backend.app.credits import is_admin_owner
    from backend.app.telemetry.pricing import get_billing_settings
    from backend.app.telemetry.usage import get_usage_window_totals

    conn = get_connection(db_path)
    admin_unlimited = is_admin_owner(owner_id, conn=conn)
    user_lim = get_user_limits(owner_id, conn=conn)
    billing = get_billing_settings(conn)

    if not admin_unlimited and any(
        user_lim[k] is not None
        for k in ("daily_token_limit", "daily_cost_limit_usd", "monthly_token_limit", "monthly_cost_limit_usd")
    ):
        if user_lim["daily_token_limit"] is not None or user_lim["daily_cost_limit_usd"] is not None:
            u_day = get_usage_window_totals(owner_id=owner_id, window="day", conn=conn)
            if user_lim["daily_token_limit"] is not None and u_day["total_tokens"] >= int(user_lim["daily_token_limit"]):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "USER_DAILY_TOKEN_LIMIT",
                        "message": "Your daily AI token limit has been reached. Try again tomorrow or contact an administrator.",
                    },
                )
            if user_lim["daily_cost_limit_usd"] is not None and u_day["cost_usd"] >= float(user_lim["daily_cost_limit_usd"]):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "USER_DAILY_COST_LIMIT",
                        "message": "Your daily AI spending quota has been reached. Contact an administrator to increase your limit.",
                    },
                )

        if user_lim["monthly_token_limit"] is not None or user_lim["monthly_cost_limit_usd"] is not None:
            u_month = get_usage_window_totals(owner_id=owner_id, window="month", conn=conn)
            if user_lim["monthly_token_limit"] is not None and u_month["total_tokens"] >= int(user_lim["monthly_token_limit"]):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "USER_MONTHLY_TOKEN_LIMIT",
                        "message": "Your monthly AI token limit has been reached. Contact an administrator.",
                    },
                )
            if user_lim["monthly_cost_limit_usd"] is not None and u_month["cost_usd"] >= float(user_lim["monthly_cost_limit_usd"]):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "USER_MONTHLY_COST_LIMIT",
                        "message": "Your monthly AI spending quota has been reached. Contact an administrator.",
                    },
                )

    if billing.get("enforce_hard_cap", True):
        if billing.get("daily_budget_usd") is not None:
            g_day = get_usage_window_totals(owner_id=None, window="day", conn=conn)
            if g_day["cost_usd"] >= float(billing["daily_budget_usd"]):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "SYSTEM_DAILY_BUDGET_REACHED",
                        "message": "The workspace daily AI budget has been reached. Contact an administrator.",
                    },
                )
        if billing.get("monthly_budget_usd") is not None:
            g_month = get_usage_window_totals(owner_id=None, window="month", conn=conn)
            if g_month["cost_usd"] >= float(billing["monthly_budget_usd"]):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "SYSTEM_MONTHLY_BUDGET_REACHED",
                        "message": "The workspace monthly AI budget has been reached. Contact an administrator.",
                    },
                )


def check_quota_or_raise(owner_id: str, quota_key: str, db_path: str = None) -> None:
    """Reserve quota or raise HTTP 429 Too Many Requests."""
    if not reserve_quota(owner_id, quota_key, db_path):
        now = datetime.now(timezone.utc)
        reset = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        labels = {"agent_turns": "research questions", "new_indexes": "new paper indexes", "semantic_retrievals": "semantic searches"}
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "DAILY_QUOTA_EXCEEDED",
                "quota": quota_key,
                "message": f"Today's limit for {labels[quota_key]} has been reached. It resets at 00:00 UTC (07:00 Vietnam). For a local installation, configure DAILY_{quota_key.upper()} on the backend.",
                "reset_at": reset.isoformat(),
            },
            headers={"Retry-After": str(max(1, int((reset - now).total_seconds())))},
        )
