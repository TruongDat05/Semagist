"""Pytest configuration and test isolation fixtures for Semagist."""

import pytest
from backend.app.core.config import get_settings
from backend.app.core.db import init_db, _local
from backend.app.cache import paper_store
from backend.app import catalog_reader


@pytest.fixture(autouse=True)
def clean_test_db(tmp_path, monkeypatch):
    """Ensure every test runs against a clean, isolated SQLite database."""
    test_db = str(tmp_path / "test_semagist.db")
    # Mock-source suites do not wait for wall-clock network pacing. Dedicated
    # gateway tests below exercise the real queue and cross-instance spacing.
    from backend.app.retrieval import arxiv_gateway
    monkeypatch.setattr(arxiv_gateway, 'API_INTERVAL', 0)
    monkeypatch.setattr(arxiv_gateway, 'HTML_INTERVAL', 0)
    monkeypatch.setenv("DB_PATH", test_db)
    monkeypatch.setenv("MOCK_PROVIDERS", "true")
    monkeypatch.setenv("API_URL", "https://provider.test")
    monkeypatch.setenv("API_KEY", "offline-test-key")
    monkeypatch.setenv("PAYMENT_ENABLED", "false")
    for key in ('PAYOS_CLIENT_ID', 'PAYOS_API_KEY', 'PAYOS_CHECKSUM_KEY'):
        monkeypatch.setenv(key, '')
    monkeypatch.setenv("CHAT_MODEL", "chat-model")
    monkeypatch.setenv("EMBEDDING_MODEL", "embedding-model")
    monkeypatch.setenv("RERANKER_MODEL", "reranker-model")
    monkeypatch.setenv("AUTH_REQUIRED", "false")  # Legacy isolated fixtures; production defaults require verified accounts.
    monkeypatch.setenv("DAILY_AGENT_TURNS", "5")
    monkeypatch.setenv("DAILY_NEW_INDEXES", "5")
    monkeypatch.setenv("DAILY_SEMANTIC_RETRIEVALS", "20")
    for provider in ('GOOGLE','GITHUB'):
        monkeypatch.setenv(provider+'_CLIENT_ID','')
        monkeypatch.setenv(provider+'_CLIENT_SECRET','')
    for env_key in (
        'EMAIL_PROVIDER', 'RESEND_API_KEY', 'RESEND_API_URL', 'EMAIL_REPLY_TO',
        'SMTP_HOST', 'SMTP_FROM', 'SMTP_USERNAME', 'SMTP_PASSWORD',
        'SMTP_USER', 'SMTP_PASS', 'MAIL_FROM_NAME', 'MAIL_FROM_EMAIL',
        'SMTP_SECURITY', 'SMTP_SECURE', 'ADMIN_INITIAL_PASSWORD',
        'OTP_EXPIRATION_MINUTES', 'OTP_MAX_ATTEMPTS', 'OTP_RESEND_COOLDOWN_SECONDS', 'OTP_LENGTH',
        'SEMAGIST_MAX_ACTIVE_RUNS', 'SEMAGIST_MAX_RUNS_PER_USER', 'SEMAGIST_MAX_SSE_PER_USER',
        'TURNSTILE_ENABLED', 'TURNSTILE_SITE_KEY', 'TURNSTILE_SECRET_KEY',
        'APP_ENVIRONMENT', 'CORS_ALLOWED_ORIGINS', 'TRUSTED_HOSTS', 'TRUSTED_PROXIES', 'SEMAGIST_ENV_FILE',
    ):
        monkeypatch.setenv(env_key, '')
    monkeypatch.setenv('AUTH_PUBLIC_BASE_URL','http://localhost:8000')

    # Clear settings cache so get_settings() picks up new DB_PATH
    get_settings.cache_clear()

    # Clear thread-local SQLite connections and in-memory caches
    if hasattr(_local, "connections"):
        for conn in _local.connections.values():
            conn.close()
        _local.connections.clear()
    paper_store._bm25_cache.clear()
    paper_store._chunks_cache.clear()
    paper_store._vectors_cache.clear()
    catalog_reader._reader_cache.clear()

    # Initialize tables
    init_db(test_db)
    yield

    # Cleanup
    if hasattr(_local, "connections"):
        for conn in _local.connections.values():
            conn.close()
        _local.connections.clear()
    paper_store._bm25_cache.clear()
    paper_store._chunks_cache.clear()
    paper_store._vectors_cache.clear()
    catalog_reader._reader_cache.clear()
    get_settings.cache_clear()
