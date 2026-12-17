"""Load and validate Semagist application configuration.

Read settings from environment variables and configuration files,
including AI provider credentials, model IDs, database paths, retrieval parameters,
and operational caps.
"""

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Literal
import ipaddress
import os
import re
import yaml
from urllib.parse import urlsplit
from pydantic import BaseModel, Field, ConfigDict, model_validator
from dotenv import load_dotenv

CHAT_TOKEN_LIMIT = 500_000
PAID_CHAT_TOKEN_LIMIT = 2_000_000

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def load_configured_env_file() -> Optional[Path]:
    """Load SEMAGIST_ENV_FILE when explicitly configured, otherwise load repo .env."""
    explicit = os.getenv("SEMAGIST_ENV_FILE", "").strip()
    if explicit:
        path = Path(explicit)
        if not path.is_absolute():
            path = REPO_ROOT / path
        if not path.is_file():
            raise FileNotFoundError(f"Configured SEMAGIST_ENV_FILE not found: {path}")
        load_dotenv(path, override=False)
        return path
    default_env = REPO_ROOT / ".env"
    if default_env.is_file():
        load_dotenv(default_env, override=False)
        return default_env
    return None


load_configured_env_file()


DEFAULT_MAIL_FROM_NAME = "Semagist Security"
_EXTENSION_ORIGIN_RE = re.compile(r"^chrome-extension://[a-p]{32}$")
_DEV_CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
_DEV_TRUSTED_HOSTS = ("localhost", "127.0.0.1", "::1", "testserver", "test")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_PROXY_PRESENCE_HEADERS = (
    "cf-connecting-ip",
    "x-forwarded-for",
    "cf-ray",
    "x-forwarded-host",
    "forwarded",
)


def _resolve_smtp_security() -> str:
    explicit = os.getenv("SMTP_SECURITY", "").strip().lower()
    if explicit in ("ssl", "starttls"):
        return explicit
    secure_flag = os.getenv("SMTP_SECURE", "").strip().lower()
    if secure_flag in ("true", "1", "yes", "ssl"):
        return "ssl"
    if secure_flag in ("false", "0", "no", "starttls"):
        return "starttls"
    try:
        port = int(os.getenv("SMTP_PORT", "465"))
    except ValueError:
        port = 465
    return "starttls" if port == 587 else "ssl"


def _resolve_mail_from_name() -> str:
    return (
        os.getenv("MAIL_FROM_NAME", "").strip().strip('"').strip("'")
        or DEFAULT_MAIL_FROM_NAME
    )


def _resolve_smtp_from() -> str:
    direct = os.getenv("SMTP_FROM", "").strip()
    if direct:
        return direct
    mail_email = os.getenv("MAIL_FROM_EMAIL", "").strip()
    if not mail_email:
        return ""
    mail_name = _resolve_mail_from_name()
    return f"{mail_name} <{mail_email}>" if mail_name else mail_email


def _csv_env(name: str, default: str = "") -> List[str]:
    raw = os.getenv(name)
    value = raw if raw is not None else default
    return [item.strip() for item in value.split(",") if item.strip()]


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("true", "1", "yes", "on")


def _default_cors_origins() -> List[str]:
    return _csv_env("CORS_ALLOWED_ORIGINS")


def _default_trusted_hosts() -> List[str]:
    return _csv_env("TRUSTED_HOSTS")


def _is_https_url(value: str) -> bool:
    parsed = urlsplit(value)
    try:
        parsed.port
    except ValueError:
        return False
    return (parsed.scheme == "https" and bool(parsed.hostname)
            and not parsed.username and not parsed.password and not parsed.fragment
            and not parsed.query and not any(ord(c) <= 32 for c in value))


def _origin_from_url(value: str) -> Optional[str]:
    parsed = urlsplit(value)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}".lower()
    return None


def _hostname_from_url(value: str) -> Optional[str]:
    parsed = urlsplit(value)
    return parsed.hostname.lower() if parsed.hostname else None


def _lookup_header(headers: Mapping[str, str], target: str) -> str:
    lower = target.lower()
    if lower in headers:
        return str(headers[lower])
    for key, val in headers.items():
        if str(key).lower() == lower:
            return str(val)
    return ""


def _parse_ip(raw: str) -> Optional[str]:
    candidate = raw.strip().split("%", 1)[0]
    if not candidate:
        return None
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def is_trusted_proxy(host: Optional[str], trusted_proxies: List[str]) -> bool:
    """Return True only if host matches an exact IP or CIDR in trusted_proxies."""
    if not host:
        return False
    normalized = _parse_ip(host)
    if normalized is None:
        return False
    addr = ipaddress.ip_address(normalized)
    for entry in trusted_proxies:
        item = entry.strip()
        if not item:
            continue
        try:
            if "/" in item:
                if addr in ipaddress.ip_network(item, strict=False):
                    return True
            else:
                if addr == ipaddress.ip_address(item):
                    return True
        except ValueError:
            continue
    return False


def resolve_client_ip(
    client_host: Optional[str],
    headers: Mapping[str, str],
    trusted_proxies: List[str],
) -> str:
    """Resolve client IP safely from Cloudflare/proxy headers only when TCP peer is trusted."""
    if not client_host:
        return "unknown"
    if not is_trusted_proxy(client_host, trusted_proxies):
        return client_host

    cf_ip = _parse_ip(_lookup_header(headers, "cf-connecting-ip"))
    if cf_ip:
        return cf_ip

    xff = _lookup_header(headers, "x-forwarded-for")
    if xff:
        hops = [part.strip() for part in xff.split(",") if part.strip()]
        for raw_hop in reversed(hops):
            hop_ip = _parse_ip(raw_hop)
            if not hop_ip:
                break
            if not is_trusted_proxy(hop_ip, trusted_proxies):
                return hop_ip

    real_ip = _parse_ip(_lookup_header(headers, "x-real-ip"))
    if real_ip:
        return real_ip
    return client_host


def extract_host_header(host_header: Optional[str]) -> Optional[str]:
    """Extract normalized lowercase hostname from an HTTP Host header, or None if invalid."""
    if not host_header:
        return None
    raw = host_header.strip()
    if not raw or any(ch.isspace() for ch in raw) or "/" in raw:
        return None
    if raw.startswith("["):
        end = raw.find("]")
        if end <= 1:
            return None
        hostname = raw[1:end]
        rest = raw[end + 1:]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
        return hostname.lower()
    if raw.count(":") > 1:
        return None
    if ":" in raw:
        hostname, port = raw.split(":", 1)
        if not hostname or not port.isdigit():
            return None
        return hostname.lower()
    return raw.lower()


def is_allowed_host(
    host_header: Optional[str],
    client_host: Optional[str],
    headers: Mapping[str, str],
    settings: "Settings",
) -> bool:
    """Validate Host header against trusted hosts, preventing forwarded host spoofing."""
    hostname = extract_host_header(host_header)
    if not hostname:
        return False

    for pattern in settings.trusted_hosts:
        candidate = pattern.lower()
        if candidate == hostname:
            return True
        if candidate.startswith("*.") and hostname.endswith(candidate[1:]) and hostname != candidate[2:]:
            return True

    has_proxy_headers = any(_lookup_header(headers, hdr) for hdr in _PROXY_PRESENCE_HEADERS)
    if (
        hostname in _LOOPBACK_HOSTS
        and not has_proxy_headers
        and client_host in ("127.0.0.1", "::1", "testclient", None)
    ):
        return True

    if hostname in ("testserver", "test") and (
        settings.app.environment == "development"
        or settings.auth_public_base_url.startswith(("http://localhost", "http://127.0.0.1"))
    ):
        return True
    return False


class AppConfig(BaseModel):
    version: str = "0.1.0"
    environment: Literal["development", "beta", "production"] = "development"

    @model_validator(mode="before")
    @classmethod
    def _normalize_environment(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("environment"), str):
            return {**data, "environment": data["environment"].strip().lower()}
        return data


class RetrievalConfig(BaseModel):
    default_mode: str = "B4"
    product_top_k: int = 5
    sparse_candidates: int = 40
    dense_candidates: int = 40
    rrf_k: int = 60
    rerank_candidates: int = 20
    embedding_model: str = Field(default_factory=lambda: os.getenv("EMBEDDING_MODEL", "").strip())
    reranker_model: str = Field(default_factory=lambda: os.getenv("RERANKER_MODEL", "").strip())
    max_passage_tokens: int = 400
    enable_discovery_early_fulltext: bool = Field(
        default_factory=lambda: _bool_env("SEMAGIST_ENABLE_DISCOVERY_EARLY_FULLTEXT", True)
    )
    enable_pdf_fulltext_fallback: bool = Field(
        default_factory=lambda: _bool_env("SEMAGIST_ENABLE_PDF_FULLTEXT_FALLBACK", True)
    )
    discovery_fulltext_max_papers: int = Field(default=2, ge=0, le=3)
    discovery_fulltext_timeout_seconds: float = Field(default=12.0, gt=0, le=30.0)
    pdf_cache_dir: str = Field(
        default_factory=lambda: os.getenv("SEMAGIST_PDF_CACHE_DIR", "").strip() or str(REPO_ROOT / "data" / "pdf_cache")
    )
    enable_evidence_focus: bool = Field(
        default_factory=lambda: _bool_env("SEMAGIST_ENABLE_EVIDENCE_FOCUS", True)
    )
    enable_layout_tables: bool = Field(
        default_factory=lambda: _bool_env("SEMAGIST_ENABLE_LAYOUT_TABLES", True)
    )
    layout_table_timeout_seconds: float = Field(default=12.0, gt=0, le=30.0)


class ModelsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generator: str = Field(default_factory=lambda: os.getenv("CHAT_MODEL", "").strip())
    deep_generator: str = Field(default_factory=lambda: os.getenv("DEEP_CHAT_MODEL", "").strip())
    vision: str = Field(default_factory=lambda: os.getenv("VISION_MODEL", "vision-model").strip())
    decision: str = Field(default_factory=lambda: os.getenv("DECISION_MODEL", "").strip())

    def generator_for(self, deep_research: bool = False) -> str:
        if deep_research and self.deep_generator:
            return self.deep_generator
        return self.generator

    def allowed_chat_models(self) -> set[str]:
        return {m for m in (self.generator, self.deep_generator) if m}


class AnsweringConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_method: Literal["P1"] = "P1"
    temperature: Literal[0.0] = 0.0
    max_recovery_rounds: Literal[1] = 1
    initial_top_k: int = Field(default=5, ge=1, le=8)
    max_recovery_queries: int = Field(default=2, ge=1, le=2)
    recovery_top_k_per_query: int = Field(default=3, ge=1, le=8)
    max_unique_parent_evidence: int = Field(default=8, ge=1, le=1024)
    max_claims: int = Field(default=12, ge=1, le=16)
    max_question_aspects: int = Field(default=6, ge=1, le=6)
    max_spans: int = Field(default=24, ge=1, le=1024)
    max_context_bytes: int = Field(default=12000, ge=128, le=500000)
    draft_max_output_tokens: int = Field(default=3072, ge=128, le=8192)
    audit_max_output_tokens: int = Field(default=3072, ge=128, le=8192)
    correction_max_output_tokens: int = Field(default=3072, ge=128, le=8192)
    enable_reasoning: bool = False
    reasoning_effort: Optional[Literal["low", "medium", "high"]] = None
    reasoning_budget_tokens: int = Field(default=0, ge=0, le=32768)
    # Serialized draft admission is distinct from the provider's token allowance.
    # This lets a long answer use spare output tokens without reserving four times
    # that allowance as input to its next audit.
    draft_max_bytes: int = Field(default=12288, ge=512, le=32768)
    final_audit_reserve_seconds: float = Field(default=30, gt=0)
    minimum_correction_seconds: float = Field(default=30, gt=0)
    recovery_retrieval_reserve_seconds: float = Field(default=10, gt=0)
    enable_normal_fulltext_budget: bool = Field(
        default_factory=lambda: _bool_env("SEMAGIST_ENABLE_NORMAL_FULLTEXT_BUDGET", True)
    )
    normal_fulltext_context_bytes: int = Field(default=36000, ge=12000, le=100000)
    normal_fulltext_max_parents: int = Field(default=16, ge=8, le=64)
    normal_fulltext_max_spans: int = Field(default=24, ge=12, le=128)
    # Evaluation only; never accepted from an HTTP request.
    adaptive_queries: bool = True
    always_recover: bool = False


class LimitsConfig(BaseModel):
    max_body_bytes: int = 1048576  # 1 MiB
    max_chunks: int = 2000
    max_tokens_per_paper: int = 320000
    max_question_chars: int = 4096
    max_history_turns: int = 6
    turn_timeout_seconds: float = 120.0
    model_timeout_seconds: float = 90.0
    max_llm_steps: int = 3
    max_provider_attempts: int = Field(default=6, ge=1, le=8)
    max_tool_calls: int = 4
    max_searches: int = 2
    max_parent_evidence: int = 8
    max_input_tokens: int = 64000
    max_output_tokens: int = 16384
    max_final_answer_tokens: int = 3072
    model_context_tokens: Optional[int] = Field(default=32768, ge=1024)


class QuotasConfig(BaseModel):
    # -1 disables a local daily cap; zero deliberately blocks new work.
    daily_new_indexes: int = Field(default=5, ge=-1)
    daily_agent_turns: int = Field(default=5, ge=-1)
    daily_semantic_retrievals: int = Field(default=20, ge=-1)


class RetentionConfig(BaseModel):
    paper_inactivity_days: int = 7
    run_retention_hours: int = 24
    operational_metadata_days: int = 7


class CapacityConfig(BaseModel):
    # Explicit deployment overrides; leave unset to retain the Admin policy.
    max_active_runs: Optional[int] = Field(default_factory=lambda: os.getenv('SEMAGIST_MAX_ACTIVE_RUNS') or None, ge=1, le=512)
    max_runs_per_user: Optional[int] = Field(default_factory=lambda: os.getenv('SEMAGIST_MAX_RUNS_PER_USER') or None, ge=1, le=32)
    max_sse_per_user: Optional[int] = Field(default_factory=lambda: os.getenv('SEMAGIST_MAX_SSE_PER_USER') or None, ge=1, le=32)
    provider_connections: int = Field(default_factory=lambda: int(os.getenv('PROVIDER_MAX_CONNECTIONS', '256')), ge=1, le=1024)
    provider_keepalive_connections: int = Field(default_factory=lambda: int(os.getenv('PROVIDER_MAX_KEEPALIVE_CONNECTIONS', '128')), ge=0, le=1024)
    provider_pool_timeout_seconds: float = Field(default_factory=lambda: float(os.getenv('PROVIDER_POOL_TIMEOUT_SECONDS', '5')), gt=0, le=60)
    max_http_requests: int = Field(default_factory=lambda: int(os.getenv('MAX_HTTP_REQUESTS', '512')), ge=128, le=4096)
    max_sse_connections: int = Field(default_factory=lambda: int(os.getenv('MAX_SSE_CONNECTIONS', '256')), ge=100, le=2048)
    min_available_memory_bytes: int = Field(default_factory=lambda: int(os.getenv('MIN_AVAILABLE_MEMORY_BYTES', '268435456')), ge=0)
    min_free_disk_bytes: int = Field(default_factory=lambda: int(os.getenv('MIN_FREE_DISK_BYTES', '1073741824')), ge=0)

    model_config = ConfigDict(validate_default=True)

    @model_validator(mode='after')
    def coherent_capacity(self):
        if self.provider_keepalive_connections > self.provider_connections:
            raise ValueError('Provider keepalive connections cannot exceed total connections.')
        if self.max_active_runs and self.max_runs_per_user and self.max_runs_per_user > self.max_active_runs:
            raise ValueError('Per-user active runs cannot exceed total active runs.')
        return self


class Settings(BaseModel):
    app: AppConfig = Field(default_factory=AppConfig)
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    answering: AnsweringConfig = Field(default_factory=AnsweringConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    quotas: QuotasConfig = Field(default_factory=QuotasConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    capacity: CapacityConfig = Field(default_factory=CapacityConfig)

    # Provider connections
    api_url: str = Field(default_factory=lambda: os.getenv("API_URL", "").strip())
    api_key: str = Field(default_factory=lambda: os.getenv("API_KEY", "").strip(), repr=False)
    vision_api_url: str = Field(default_factory=lambda: os.getenv("VISION_API_URL", "").strip())
    vision_api_key: str = Field(default_factory=lambda: os.getenv("VISION_API_KEY", "").strip(), repr=False)
    decision_api_url: str = Field(default_factory=lambda: os.getenv("DECISION_API_URL", "").strip())
    decision_api_key: str = Field(default_factory=lambda: os.getenv("DECISION_API_KEY", "").strip(), repr=False)
    retrieval_api_url: str = Field(default_factory=lambda: os.getenv("RETRIEVAL_API_URL", "").strip())
    retrieval_api_key: str = Field(default_factory=lambda: os.getenv("RETRIEVAL_API_KEY", "").strip(), repr=False)
    mock_providers: bool = Field(default_factory=lambda: os.getenv("MOCK_PROVIDERS", "false").lower() in ("true", "1", "yes"))

    auth_required: bool = Field(default_factory=lambda: os.getenv('AUTH_REQUIRED', 'true').lower() not in ('false', '0', 'no'))
    email_provider: Literal['smtp', 'resend'] = Field(
        default_factory=lambda: (os.getenv('EMAIL_PROVIDER', 'smtp').strip().lower() or 'smtp')
    )
    mail_from_name: str = Field(default_factory=_resolve_mail_from_name)
    email_reply_to: str = Field(default_factory=lambda: os.getenv('EMAIL_REPLY_TO', '').strip())
    resend_api_key: str = Field(default_factory=lambda: os.getenv('RESEND_API_KEY', '').strip())
    resend_api_url: str = Field(default_factory=lambda: (os.getenv('RESEND_API_URL', 'https://api.resend.com/emails').strip() or 'https://api.resend.com/emails'))
    smtp_host: str = Field(default_factory=lambda: os.getenv('SMTP_HOST', '').strip())
    smtp_port: int = Field(default_factory=lambda: int(os.getenv('SMTP_PORT', '465')))
    smtp_username: str = Field(default_factory=lambda: (os.getenv('SMTP_USERNAME') or os.getenv('SMTP_USER') or '').strip())
    smtp_password: str = Field(default_factory=lambda: os.getenv('SMTP_PASSWORD') or os.getenv('SMTP_PASS') or '')
    smtp_from: str = Field(default_factory=_resolve_smtp_from)
    smtp_security: Literal['ssl', 'starttls'] = Field(default_factory=_resolve_smtp_security)
    smtp_ca_file: str = Field(default_factory=lambda: os.getenv('SMTP_CA_FILE', '').strip())
    otp_expiration_minutes: int = Field(default_factory=lambda: int((os.getenv('OTP_EXPIRATION_MINUTES') or '5').strip()), ge=1, le=60)
    otp_length: int = Field(default_factory=lambda: int((os.getenv('OTP_LENGTH') or '6').strip()), ge=6, le=8)
    otp_max_attempts: int = Field(default_factory=lambda: int((os.getenv('OTP_MAX_ATTEMPTS') or '5').strip()), ge=1, le=20)
    otp_resend_cooldown_seconds: int = Field(default_factory=lambda: int((os.getenv('OTP_RESEND_COOLDOWN_SECONDS') or '60').strip()), ge=1, le=600)
    usd_to_vnd_rate: float = Field(default_factory=lambda: float(os.getenv('USD_TO_VND_RATE', '25400')))

    # Payment gateway (payOS VietQR)
    payment_provider: str = Field(default_factory=lambda: os.getenv('PAYMENT_PROVIDER', 'payos').strip().lower())
    payment_enabled: bool = Field(default_factory=lambda: os.getenv('PAYMENT_ENABLED', 'false').strip().lower() in ('true', '1', 'yes'))
    payos_client_id: str = Field(default_factory=lambda: os.getenv('PAYOS_CLIENT_ID', '').strip())
    payos_api_key: str = Field(default_factory=lambda: os.getenv('PAYOS_API_KEY', '').strip())
    payos_checksum_key: str = Field(default_factory=lambda: os.getenv('PAYOS_CHECKSUM_KEY', '').strip())
    payment_expiration_minutes: int = Field(default_factory=lambda: int((os.getenv('PAYMENT_EXPIRATION_MINUTES') or '15').strip()), ge=1, le=1440)
    payment_currency: str = Field(default_factory=lambda: (os.getenv('PAYMENT_CURRENCY') or 'VND').strip().upper())
    payment_return_url: str = Field(default_factory=lambda: os.getenv('PAYMENT_RETURN_URL', '').strip())
    payment_cancel_url: str = Field(default_factory=lambda: os.getenv('PAYMENT_CANCEL_URL', '').strip())

    # Database & origins
    cors_allowed_origins: List[str] = Field(default_factory=_default_cors_origins)
    trusted_hosts: List[str] = Field(default_factory=_default_trusted_hosts)
    trusted_proxies: List[str] = Field(default_factory=lambda: (
        [] if os.getenv("TRUSTED_PROXIES", "").strip().lower() == "none"
        else [v.strip() for v in (os.getenv("TRUSTED_PROXIES", "").strip() or "127.0.0.1,::1").split(",") if v.strip()]
    ))
    db_path: str = Field(default_factory=lambda: os.getenv("DB_PATH", str(REPO_ROOT / "semagist.db")))
    web_dist_path: str = Field(default_factory=lambda: os.getenv('WEB_DIST_PATH', str(REPO_ROOT / 'web' / 'dist')))
    auth_public_base_url: str = Field(default_factory=lambda: os.getenv("AUTH_PUBLIC_BASE_URL", "http://localhost:8000"))
    auth_frontend_url: str = Field(default_factory=lambda: os.getenv('AUTH_FRONTEND_URL', 'http://localhost:5173'))
    auth_redirect_uris: List[str] = Field(default_factory=lambda: [
        value.strip() for value in os.getenv('AUTH_REDIRECT_URIS',
        'http://localhost:5173/,http://127.0.0.1:5173/').split(',') if value.strip()])
    auth_session_seconds: int = Field(default_factory=lambda: int(os.getenv('AUTH_SESSION_SECONDS', '604800')), ge=300, le=2592000)
    google_client_id: str = Field(default_factory=lambda: os.getenv("GOOGLE_CLIENT_ID", ""))
    google_client_secret: str = Field(default_factory=lambda: os.getenv("GOOGLE_CLIENT_SECRET", ""))
    github_client_id: str = Field(default_factory=lambda: os.getenv("GITHUB_CLIENT_ID", ""))
    github_client_secret: str = Field(default_factory=lambda: os.getenv("GITHUB_CLIENT_SECRET", ""))
    turnstile_enabled: bool = Field(
        default_factory=lambda: os.getenv("TURNSTILE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    )
    turnstile_site_key: str = Field(default_factory=lambda: os.getenv("TURNSTILE_SITE_KEY", "").strip())
    turnstile_secret_key: str = Field(default_factory=lambda: os.getenv("TURNSTILE_SECRET_KEY", "").strip())

    @model_validator(mode='after')
    def secure_production_auth(self):
        explicit_cors = "cors_allowed_origins" in self.model_fields_set or bool(os.getenv("CORS_ALLOWED_ORIGINS", "").strip())
        if not explicit_cors:
            if self.app.environment == "development":
                self.cors_allowed_origins = list(_DEV_CORS_ORIGINS)
            else:
                derived = []
                for candidate in (self.auth_frontend_url, self.auth_public_base_url):
                    origin = _origin_from_url(candidate)
                    if origin and origin.startswith("https://") and origin not in derived:
                        derived.append(origin)
                self.cors_allowed_origins = derived

        explicit_hosts = "trusted_hosts" in self.model_fields_set or bool(os.getenv("TRUSTED_HOSTS", "").strip())
        if not explicit_hosts:
            hosts = []
            for candidate in (self.auth_public_base_url, self.auth_frontend_url, *self.cors_allowed_origins):
                host = _hostname_from_url(candidate)
                if host and host not in hosts:
                    hosts.append(host)
            if self.app.environment == "development":
                for dev_host in _DEV_TRUSTED_HOSTS:
                    if dev_host not in hosts:
                        hosts.append(dev_host)
            self.trusted_hosts = hosts

        if self.app.environment != 'development':
            if not self.auth_required:
                raise ValueError('AUTH_REQUIRED must be true outside development.')
            database = Path(self.db_path).resolve()
            if self.db_path == ':memory:' or database == REPO_ROOT / 'semagist.db':
                raise ValueError('Beta/production require a separate persistent DB_PATH; the development database is protected.')
            self.db_path = str(database)
            for value in [self.auth_public_base_url, self.auth_frontend_url, *self.auth_redirect_uris]:
                if not _is_https_url(value):
                    raise ValueError('Authentication URLs must use HTTPS outside development.')
            for value in (self.auth_public_base_url, self.auth_frontend_url):
                if urlsplit(value).path not in ('', '/'):
                    raise ValueError('Authentication base URLs must be origins without a path.')
            for origin in self.cors_allowed_origins:
                if not (_EXTENSION_ORIGIN_RE.fullmatch(origin) or (
                    _is_https_url(origin) and _origin_from_url(origin) == origin
                )):
                    raise ValueError('CORS origins must use HTTPS (or exact chrome-extension:// origin) outside development.')
            if not self.trusted_hosts or any('*' in host or '://' in host or '/' in host for host in self.trusted_hosts):
                raise ValueError('TRUSTED_HOSTS must contain exact hostnames outside development.')
            for proxy in self.trusted_proxies:
                try:
                    network = ipaddress.ip_network(proxy, strict=False)
                    if network.prefixlen == 0:
                        raise ValueError('Do not trust every proxy.')
                except ValueError as exc:
                    raise ValueError('TRUSTED_PROXIES must contain explicit IPs or restricted CIDRs.') from exc
        return self


def load_yaml_config(path: Path) -> Dict[str, Any]:
    if path.is_file():
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


@lru_cache()
def _default_settings() -> Settings:
    load_configured_env_file()
    yaml_data = load_yaml_config(REPO_ROOT / "configs" / "product_mvp.yaml")
    if os.getenv('APP_ENVIRONMENT'):
        yaml_data.setdefault('app', {})['environment'] = os.environ['APP_ENVIRONMENT'].strip().lower()
    if os.getenv("CHAT_MODEL", "").strip():
        yaml_data.setdefault("models", {})["generator"] = os.environ["CHAT_MODEL"].strip()
        # Legacy single-model deployments use their explicitly configured model for both modes.
        yaml_data["models"]["deep_generator"] = ""
    if "DEEP_CHAT_MODEL" in os.environ:
        yaml_data.setdefault("models", {})["deep_generator"] = os.environ["DEEP_CHAT_MODEL"].strip()
    if 'VISION_MODEL' in os.environ:
        yaml_data.setdefault('models', {})['vision'] = os.environ['VISION_MODEL'].strip()
    if "DECISION_MODEL" in os.environ:
        yaml_data.setdefault("models", {})["decision"] = os.environ["DECISION_MODEL"].strip()
    retrieval = yaml_data.setdefault("retrieval", {})
    if os.getenv("EMBEDDING_MODEL"):
        retrieval["embedding_model"] = os.environ["EMBEDDING_MODEL"].strip()
    if os.getenv("RERANKER_MODEL"):
        retrieval["reranker_model"] = os.environ["RERANKER_MODEL"].strip()
    for key in ("enable_discovery_early_fulltext", "enable_pdf_fulltext_fallback",
                "enable_layout_tables", "enable_evidence_focus", "enable_normal_fulltext_budget"):
        env_name = "SEMAGIST_" + key.upper()
        if os.getenv(env_name, "").strip():
            section = "answering" if key == "enable_normal_fulltext_budget" else "retrieval"
            yaml_data.setdefault(section, {})[key] = os.environ[env_name].strip()
    quotas = yaml_data.setdefault("quotas", {})
    for key in QuotasConfig.model_fields:
        if key.upper() in os.environ:
            quotas[key] = os.environ[key.upper()]
    return Settings(**yaml_data)


# Per-evaluation settings never mutate the product singleton or leak between methods.
from contextvars import ContextVar
from contextlib import contextmanager
_settings_override = ContextVar("semagist_settings", default=None)


def get_settings() -> Settings:
    return _settings_override.get() or _default_settings()


get_settings.cache_clear = _default_settings.cache_clear


@contextmanager
def settings_context(settings):
    token = _settings_override.set(settings)
    try:
        yield settings
    finally:
        _settings_override.reset(token)
