"""Initialize the Semagist FastAPI application.

Expose the ASGI app at backend.app.main:app, mount routers under
/api/v1, and serve GET /api/v1/health.

Manage configuration, SQLite, provider connections, and background tasks
through the lifespan of a single process. On restart, let ingest and
runs recover their respective state.
"""

from contextlib import asynccontextmanager
import asyncio
import logging
import secrets
from typing import AsyncGenerator
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from pydantic import BaseModel

from backend.app.core.config import get_settings, is_allowed_host, is_trusted_proxy
from backend.app.core.db import get_connection, init_db
from backend.app.routes import session, papers, retrieve, agent, account, accounts, annotations, auth, catalog, admin, stem


class HealthResponse(BaseModel):
    status: str
    version: str


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application lifespan: initialize SQLite and background pools."""
    settings = get_settings()
    init_db(settings.db_path)
    from backend.app.cache.paper_store import cache_policy
    from backend.app.cache.runtime import pool
    policy = cache_policy()
    with pool.lock:
        pool.budget, pool.ttl = policy['ram_budget_bytes'], policy['ttl_seconds']
        pool.trim()
    from backend.app.core.admin_bootstrap import bootstrap_super_admin
    bootstrap_super_admin(db_path=settings.db_path, require_env=False)
    from backend.app.agent.runs import recover_interrupted_runs
    from backend.app.credits import reconcile_holds
    recover_interrupted_runs()
    reconcile_holds(older_than_seconds=0)
    from backend.app.routes.accounts import flush_email_outbox
    async def email_worker():
        while True:
            try:
                await asyncio.to_thread(flush_email_outbox)
            except Exception:
                logging.getLogger(__name__).error('Transactional email worker failed; queued messages will retry.')
            await asyncio.sleep(30)
    worker = asyncio.create_task(email_worker())
    async def maintenance():
        from backend.app.cache.paper_store import purge_derived_artifacts
        from backend.app.core.db import checkpoint_database
        while True:
            await asyncio.sleep(60)
            try:
                await asyncio.to_thread(purge_derived_artifacts)
                await asyncio.to_thread(checkpoint_database)
            except Exception:
                logging.getLogger(__name__).exception('Derived artifact maintenance failed')
    maintenance_worker = asyncio.create_task(maintenance())
    async def admin_reporting_worker():
        from backend.app.telemetry.admin_reporting import capture_snapshots
        while True:
            try:
                await asyncio.to_thread(capture_snapshots)
            except Exception:
                logging.getLogger(__name__).exception('Admin reporting snapshot failed')
            await asyncio.sleep(60)
    reporting_worker = asyncio.create_task(admin_reporting_worker())
    from backend.app.research_metadata.prewarm import prewarm_enabled, prewarm_loop
    from backend.app.research_metadata.arxiv_sync import sync_loop
    from backend.app.research_metadata.local_index import _enabled_flag
    metadata_worker = None
    if not settings.mock_providers and _enabled_flag() is True:
        metadata_worker = asyncio.create_task(sync_loop(), name="arxiv-sync")
    elif prewarm_enabled():
        metadata_worker = asyncio.create_task(prewarm_loop(), name="arxiv-prewarm")
    try:
        yield
    finally:
        from backend.app.agent.runs import shutdown_runs
        from backend.app.cache.runtime import shutdown_cache
        if metadata_worker is not None:
            metadata_worker.cancel()
            await asyncio.gather(metadata_worker, return_exceptions=True)
        await shutdown_runs()
        reporting_worker.cancel()
        await asyncio.gather(reporting_worker, return_exceptions=True)
        maintenance_worker.cancel()
        await asyncio.gather(maintenance_worker, return_exceptions=True)
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass
        await shutdown_cache()
        from backend.app.providers.client import close_provider_clients
        await close_provider_clients()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    from backend.app.core.capacity import single_node_lock
    with single_node_lock():
        async with _lifespan(app):
            yield


_startup_settings = get_settings()
_is_dev = _startup_settings.app.environment == "development"

app = FastAPI(
    title="Semagist",
    version="0.1.0",
    description="Evidence-Grounded Research Paper Assistant API",
    lifespan=lifespan,
    docs_url="/docs" if _is_dev else None,
    redoc_url="/redoc" if _is_dev else None,
    openapi_url="/openapi.json" if _is_dev else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_startup_settings.cors_allowed_origins,
    allow_origin_regex=r"chrome-extension://[a-p]{32}" if _is_dev else None,
    allow_credentials=False,  # Sessions use explicit bearer tokens, never browser cookies.
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)


_SENSITIVE_VALIDATION_FIELDS = frozenset({
    "password", "current_password", "new_password", "confirm_password",
    "token", "reset_token", "code", "otp", "secret", "api_key", "key",
    "images", "data_url",
})
_SENSITIVE_VALIDATION_PREFIXES = (
    "/api/v1/agent/",
    "/api/v1/auth/", "/api/v1/account", "/api/v1/admin/", "/api/v1/payments/", "/api/v1/credits/",
)


@app.exception_handler(RequestValidationError)
async def _sanitized_validation_handler(request: Request, exc: RequestValidationError):
    redact_all = request.url.path.startswith(_SENSITIVE_VALIDATION_PREFIXES)
    cleaned = []
    for err in exc.errors():
        item = dict(err)
        loc_parts = {str(part).lower() for part in item.get("loc", ())}
        if redact_all or (loc_parts & _SENSITIVE_VALIDATION_FIELDS):
            item.pop("input", None)
        cleaned.append(item)
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(cleaned)})


def _is_https_request(scope, req_headers: Headers, settings) -> bool:
    if scope.get("scheme") == "https":
        return True
    client_host = scope["client"][0] if scope.get("client") else None
    if not is_trusted_proxy(client_host, settings.trusted_proxies):
        return False
    if req_headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https":
        return True
    cf_visitor = req_headers.get("cf-visitor", "").lower()
    return '"scheme":"https"' in cf_visitor or '"scheme": "https"' in cf_visitor


class AuthenticationHeaders:
    """Enforce trusted hosts, non-dev docs lockdown, no-cache API rules, and security headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        settings = get_settings()
        req_headers = Headers(scope=scope)
        path = scope.get("path", "")
        client_host = scope["client"][0] if scope.get("client") else None

        is_api = path.startswith("/api/v1/")
        private = (
            is_api
            or path.startswith("/api/")
            or bool(req_headers.get("authorization"))
        )
        is_https = _is_https_request(scope, req_headers, settings)
        # Preserve the TCP peer for rate limits; only normalize the URL scheme.
        if is_https:
            scope = {**scope, "scheme": "https"}
        request_id = secrets.token_hex(12)
        started = False

        async def secured_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers['X-Request-ID'] = request_id
                content_type = headers.get("content-type", "").lower()
                is_stream = (
                    content_type.startswith("text/event-stream")
                    or content_type.startswith("application/x-ndjson")
                    or "no-transform" in headers.get("cache-control", "").lower()
                )
                if is_stream:
                    headers["Cache-Control"] = "no-store, no-cache, no-transform"
                    headers["Pragma"] = "no-cache"
                    headers["X-Accel-Buffering"] = "no"
                    headers["Vary"] = "Authorization, Origin"
                elif private:
                    headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
                    headers["Pragma"] = "no-cache"
                    headers["Vary"] = "Authorization, Origin"
                if private or is_stream:
                    headers['CDN-Cache-Control'] = 'no-store'
                    headers['Cloudflare-CDN-Cache-Control'] = 'no-store'
                if private:
                    headers["Referrer-Policy"] = "no-referrer"
                elif "referrer-policy" not in headers:
                    headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                # Observe policy violations before enforcing a policy on the reader.
                # No report endpoint: source text/tokens are never collected in reports.
                headers['Content-Security-Policy-Report-Only'] = (
                    "default-src 'self'; script-src 'self' https://static.cloudflareinsights.com https://challenges.cloudflare.com; object-src 'none'; base-uri 'self'; "
                    "frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data: blob: https://arxiv.org https://www.arxiv.org https://static.arxiv.org https://export.arxiv.org; "
                    "font-src 'self' data:; connect-src 'self' https://challenges.cloudflare.com; media-src 'self' blob:; frame-src 'self' blob: https://challenges.cloudflare.com"
                )
                headers['Permissions-Policy'] = (
                    'camera=(), microphone=(), geolocation=(), payment=(), usb=(), '
                    'serial=(), clipboard-read=(self), clipboard-write=(self), fullscreen=(self)'
                )
                if settings.app.environment != "development" and is_https:
                    headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            await send(message)

        if not is_allowed_host(req_headers.get("host"), client_host, req_headers, settings):
            return await JSONResponse(status_code=400, content={"detail": "Invalid host header"})(scope, receive, secured_send)
        if settings.app.environment != "development" and (
            path in ("/docs", "/redoc", "/openapi.json")
            or path.startswith(("/docs/", "/redoc/"))
        ):
            return await JSONResponse(status_code=404, content={"detail": "Not found"})(scope, receive, secured_send)
        # No ambient cookie authentication: mutations require explicit bearer tokens.
        # Also reject browser-originated cross-site writes, including login CSRF.
        origin = req_headers.get('origin')
        if (settings.app.environment != 'development' and is_api
                and scope['method'] in {'POST', 'PUT', 'PATCH', 'DELETE'}
                and path != '/api/v1/payments/payos/webhook'
                and origin and origin not in settings.cors_allowed_origins):
            return await JSONResponse(status_code=403, content={'detail': 'Origin is not allowed.'})(scope, receive, secured_send)
        try:
            await self.app(scope, receive, secured_send)
        except Exception as error:
            # Never log query strings, request bodies, provider exceptions or tokens.
            logging.getLogger(__name__).error('Request failed (request_id=%s, error_type=%s).', request_id, type(error).__name__)
            if not started:
                await JSONResponse(status_code=500, content={'detail': 'Internal server error', 'request_id': request_id})(scope, receive, secured_send)
            else:
                raise RuntimeError('Streaming response interrupted; request_id=' + request_id) from None


from backend.app.core.capacity import RequestCapacity
app.add_middleware(RequestCapacity)
app.add_middleware(AuthenticationHeaders)

# Root/versioned health check
@app.get("/api/v1/health", response_model=HealthResponse, tags=["health"])
async def get_health() -> HealthResponse:
    """Return backend health and version after verifying SQLite readiness."""
    settings = get_settings()
    try:
        row = get_connection(settings.db_path).execute("SELECT 1").fetchone()
        if not row or row[0] != 1:
            raise RuntimeError("health probe failed")
    except Exception:
        logging.getLogger(__name__).warning("Health check database probe failed.")
        raise HTTPException(status_code=503, detail="Service unavailable")
    return HealthResponse(status="ok", version=settings.app.version)


# Mount routers under /api/v1
app.include_router(session.router, prefix="/api/v1")
app.include_router(papers.router, prefix="/api/v1")
app.include_router(retrieve.router, prefix="/api/v1")
app.include_router(agent.router, prefix="/api/v1")
app.include_router(account.router, prefix="/api/v1")
app.include_router(annotations.router, prefix="/api/v1")
app.include_router(accounts.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(catalog.router, prefix="/api/v1")
app.include_router(stem.router, prefix="/api/v1")
app.include_router(admin.router, prefix="/api/v1")
from backend.app.routes import credits, operations, notebooks, payments
app.include_router(credits.router, prefix="/api/v1")
app.include_router(operations.router, prefix="/api/v1")
app.include_router(notebooks.router, prefix="/api/v1")
app.include_router(payments.router, prefix="/api/v1")

# A normal website is available independently of the optional Chrome companion.
# Register after all API routes so the API remains authoritative.
from backend.app.web import mount_website
from backend.app.core.config import REPO_ROOT
mount_website(app, (REPO_ROOT / _startup_settings.web_dist_path).resolve())
