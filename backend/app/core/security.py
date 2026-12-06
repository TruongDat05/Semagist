"""Enforce caller authentication, account status, password rotation, and RBAC.

Authenticate HTTP callers via bearer tokens and derive the owner identity
for scoping all paper, index, retrieval, account, and admin operations.
"""

import hashlib
import time
from typing import Any, Dict, Optional
from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from backend.app.core.config import get_settings

security_scheme = HTTPBearer(auto_error=False)


def _lookup_verified_session(token: str) -> Optional[Dict[str, Any]]:
    from backend.app.core.db import get_connection
    row = get_connection().execute(
        """
        SELECT a.account_id, a.email, a.full_name, a.verified,
               COALESCE(g.role, 'user') AS role,
               COALESCE(g.is_active, 1) AS is_active,
               COALESCE(g.must_change_password, 0) AS must_change_password,
               COALESCE(g.last_active_at, a.created_at) AS last_active_at
        FROM account_sessions s
        JOIN accounts a ON a.account_id = s.account_id
        LEFT JOIN account_governance g ON g.account_id = a.account_id
        WHERE s.token_hash = ? AND s.expires_at > ? AND a.verified = 1
        """,
        (hashlib.sha256(token.encode()).hexdigest(), time.time()),
    ).fetchone()
    return dict(row) if row else None


def _touch_last_active(account_id: str, last_active_at: float) -> None:
    now = time.time()
    if now - float(last_active_at or 0) < 60:
        return
    try:
        from backend.app.core.db import transaction
        with transaction() as conn:
            conn.execute(
                """
                INSERT INTO account_governance (account_id, role, is_active, must_change_password, registration_method, last_active_at, updated_at)
                VALUES (?, 'user', 1, 0, 'email', ?, ?)
                ON CONFLICT(account_id) DO UPDATE SET last_active_at = excluded.last_active_at
                """,
                (account_id, now, now),
            )
    except Exception:
        pass


def _extract_token(credentials: Optional[HTTPAuthorizationCredentials]) -> str:
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = credentials.credentials.strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Empty authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token


async def get_authenticated_account_allow_password_change(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_scheme),
) -> Dict[str, Any]:
    """Validate bearer session for verified, active accounts (including first-login password rotation)."""
    token = _extract_token(credentials)
    account = _lookup_verified_session(token)
    if not account:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in with a verified account to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not account["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been suspended. Contact an administrator.",
        )
    _touch_last_active(account["account_id"], account["last_active_at"])
    return account


async def get_current_user_allow_password_change(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_scheme),
) -> str:
    """Return owner_id for /auth/me, /auth/change-password, and /auth/signout."""
    settings = get_settings()
    if settings.auth_required:
        account = await get_authenticated_account_allow_password_change(credentials)
        return account["account_id"]
    return await get_current_user(credentials)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_scheme),
) -> str:
    """Extract and validate the owner identity from the bearer token."""
    token = _extract_token(credentials)
    settings = get_settings()
    if settings.auth_required:
        account = _lookup_verified_session(token)
        if not account:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sign in with a verified account to continue.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not account["is_active"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account has been suspended. Contact an administrator.",
            )
        if account["must_change_password"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Password change required on first login before accessing the workspace.",
            )
        _touch_last_active(account["account_id"], account["last_active_at"])
        return account["account_id"]

    if token == "dev-default-user" and settings.app.environment != "development":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Shared default identity is not permitted outside development environment",
            headers={"WWW-Authenticate": "Bearer"},
        )

    from backend.app.core.db import get_connection
    row = get_connection().execute(
        "SELECT owner_id FROM sessions WHERE token_hash = ?",
        (hashlib.sha256(token.encode()).hexdigest(),),
    ).fetchone()
    if row:
        return row["owner_id"]
    if settings.app.environment != "development":
        raise HTTPException(status_code=401, detail="Invalid session token")

    # In development/test mode when AUTH_REQUIRED=false, any non-empty bearer token identifies the user.
    return token


async def require_product_access(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_scheme),
) -> None:
    """Gate the former public catalogue; legacy offline fixtures can opt out."""
    if get_settings().auth_required:
        await get_current_user(credentials)


async def require_admin(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_scheme),
    request: Request = None,
) -> Dict[str, Any]:
    """Enforce server-side admin/super_admin RBAC regardless of AUTH_REQUIRED."""
    account = await get_authenticated_account_allow_password_change(credentials)
    if account["must_change_password"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password change required before accessing administrator controls.",
        )
    if account["role"] not in ("admin", "super_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges required.",
        )
    if request is not None and request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}:
        from backend.app.core.db import get_connection
        from backend.app.routes.accounts import require_recent
        try:
            require_recent(get_connection(), request, account['account_id'])
        except HTTPException as error:
            raise HTTPException(403, detail={
                'code': 'ADMIN_REAUTH_REQUIRED',
                'message': 'Confirm your password or sign in again before performing this administrator action.',
            }) from error
    return account


async def require_super_admin(
    admin: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Enforce Super Admin privilege for sensitive role/governance actions."""
    if admin["role"] != "super_admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Super Admin privileges required for this action.",
        )
    return admin
