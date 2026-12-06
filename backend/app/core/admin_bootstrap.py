"""Idempotent Super Admin bootstrap using Argon2id and environment-only secrets.

Reads ADMIN_INITIAL_PASSWORD from the environment / local .env file and never
stores or hardcodes credentials in source code or migrations.
"""

import json
import os
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from backend.app.core.db import init_db, transaction

DEFAULT_ADMIN_EMAIL = ""


def bootstrap_super_admin(
    *,
    db_path: Optional[str] = None,
    reset_password: bool = False,
    require_env: bool = False,
) -> Dict[str, Any]:
    """Create or ensure the Super Admin account idempotently.

    Create a missing account only. Existing governance and verification are never
    changed at startup. An explicit reset may rotate a verified, active Super
    Admin password, but cannot grant privileges or reactivate an account.
    """
    from backend.app.core.config import load_configured_env_file
    from backend.app.routes.accounts import argon2id_hash, ensure_governance, revoke_sessions

    load_configured_env_file()
    admin_email = (os.getenv("ADMIN_EMAIL") or DEFAULT_ADMIN_EMAIL).strip().lower()
    initial_password = os.getenv("ADMIN_INITIAL_PASSWORD", "")

    if not initial_password:
        if require_env:
            raise RuntimeError(
                "ADMIN_INITIAL_PASSWORD is missing. Set ADMIN_INITIAL_PASSWORD (12-128 characters) in .env before running bootstrap."
            )
        return {"status": "skipped", "reason": "ADMIN_INITIAL_PASSWORD not configured", "email": admin_email}

    if not admin_email:
        raise ValueError("ADMIN_EMAIL must be set before administrator bootstrap.")

    if not 12 <= len(initial_password) <= 128:
        raise ValueError("ADMIN_INITIAL_PASSWORD must be between 12 and 128 characters.")

    init_db(db_path)
    now = time.time()
    now_iso = datetime.now(timezone.utc).isoformat()

    with transaction(db_path) as conn:
        existing = conn.execute(
            """SELECT a.account_id, a.password_hash, a.verified,
                      COALESCE(g.role, 'user') AS role, COALESCE(g.is_active, 1) AS is_active
               FROM accounts a LEFT JOIN account_governance g USING(account_id) WHERE a.email = ?""",
            (admin_email,),
        ).fetchone()

        if existing is None:
            account_id = "acct_" + secrets.token_hex(16)
            hashed = argon2id_hash(initial_password)
            conn.execute(
                """
                INSERT INTO accounts (
                    account_id, email, password_hash, full_name, phone, personal_info,
                    research_interests, verified, bonus_eligible, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, ?)
                """,
                (
                    account_id,
                    admin_email,
                    hashed,
                    "Semagist Super Admin",
                    "",
                    "Platform Super Administrator",
                    "Platform Administration",
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO profiles (owner_id, name, research_area)
                VALUES (?, ?, ?)
                ON CONFLICT(owner_id) DO NOTHING
                """,
                (account_id, "Semagist Super Admin", "Platform Administration"),
            )
            ensure_governance(
                conn,
                account_id,
                registration_method="bootstrap",
                role="super_admin",
                is_active=1,
                must_change_password=1,
                last_active_at=now,
            )
            try:
                from backend.app.entitlements import claim_welcome
                if conn.execute("SELECT 1 FROM credit_campaigns WHERE campaign_id='welcome'").fetchone():
                    claim_welcome(conn, account_id)
            except Exception:
                pass
            conn.execute(
                """
                INSERT INTO admin_audit_logs (actor_id, action, target_id, details_json, created_at)
                VALUES ('system_bootstrap', 'bootstrap_super_admin', ?, ?, ?)
                """,
                (account_id, json.dumps({"email": admin_email, "role": "super_admin"}), now_iso),
            )
            return {
                "status": "created",
                "account_id": account_id,
                "email": admin_email,
                "role": "super_admin",
                "must_change_password": True,
            }

        account_id = existing["account_id"]
        if reset_password:
            if not (existing["verified"] and existing["is_active"] and existing["role"] == "super_admin"):
                raise ValueError("Password reset requires an existing verified, active Super Admin; bootstrap never changes account privileges.")
            hashed = argon2id_hash(initial_password)
            conn.execute(
                "UPDATE accounts SET password_hash = ?, verified = 1 WHERE account_id = ?",
                (hashed, account_id),
            )
            ensure_governance(
                conn,
                account_id,
                must_change_password=1,
            )
            revoke_sessions(conn, account_id)
            conn.execute(
                """
                INSERT INTO admin_audit_logs (actor_id, action, target_id, details_json, created_at)
                VALUES ('system_bootstrap', 'reset_super_admin_password', ?, ?, ?)
                """,
                (account_id, json.dumps({"email": admin_email}), now_iso),
            )
            return {
                "status": "password_reset",
                "account_id": account_id,
                "email": admin_email,
                "role": "super_admin",
                "must_change_password": True,
            }

        return {
            "status": "already_exists",
            "account_id": account_id,
            "email": admin_email,
            "role": existing["role"],
        }
