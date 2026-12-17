"""Pytest configuration and test isolation fixtures for Semagist."""

import pytest
from backend.app.core.config import get_settings
from backend.app.core.db import init_db, _local
from backend.app.cache import paper_store
from backend.app import catalog_reader


TEST_ADMIN_EMAIL = "admin@example.test"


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
    monkeypatch.setenv("ADMIN_EMAIL", TEST_ADMIN_EMAIL)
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

    for name in (
        "VISION_API_URL", "VISION_API_KEY", "DECISION_API_URL", "DECISION_API_KEY",
        "RETRIEVAL_API_URL", "RETRIEVAL_API_KEY", "DECISION_MODEL", "DEEP_CHAT_MODEL",
        "SEMAGIST_STEM", "SEMAGIST_ARXIV_WORKSPACE_ACCESS", "SEMAGIST_STEM_CC_READER",
        "SEMAGIST_OPENALEX", "SEMAGIST_CROSSREF", "OPENALEX_API_KEY", "CROSSREF_MAILTO",
        "ARXIV_LOCAL_INDEX_PATH", "ARXIV_LOCAL_INDEX_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / "empty.env"
    env_file.touch()
    monkeypatch.setenv("SEMAGIST_ENV_FILE", str(env_file))
    monkeypatch.setenv("SEMAGIST_PDF_CACHE_DIR", str(tmp_path / "pdf_cache"))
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


@pytest.fixture(autouse=True)
def licensed_synthetic_papers(request, monkeypatch):
    """Existing pipeline suites use synthetic papers licensed for every test action.

    Scope the mock to these suites, never to production code or policy tests.
    New tests exercise unknown permissions by default.
    """
    if request.path.stem not in {
        "test_agenthop_v1", "test_benchmark_pipelines_and_runner", "test_evaluation", "test_offline_boundaries",
        "test_multilingual_answers", "test_account_memory", "test_agent_runs", "test_artifact_cache", "test_brd_behavior",
        "test_retrieval", "test_harness_observability", "test_confirmed_regressions", "test_research_providers", "test_capacity", "test_chat_experience", "test_conversation_titles",
        "test_d1_balanced_integration", "test_image_chat", "test_paper_routes",
        "test_provider_and_paper_links", "test_reader_cache", "test_research_boundaries",
        "test_research_memory_upgrade", "test_research_workspace", "test_response_progress",
        "test_review_fixes", "test_runtime_controls", "test_scholarly", "test_security_remediation",
        "test_self_healing", "test_speed_and_legal_routes", "test_paper_figures",
    }:
        return
    from backend.app import policy
    monkeypatch.setattr(policy, "observation", lambda edition, action: {
        "outcome": "allow", "evidence": "https://fixture.test/license", "expires": 4102444800,
    })
