"""Consumption scopes must reconcile across charts, request logs and CSV."""
import csv
import io

from fastapi.testclient import TestClient

from backend.app.core.config import get_settings
from backend.app.core.db import get_connection, transaction
from backend.app.core.security import require_admin
from backend.app.main import app
from backend.app.telemetry.usage import record_usage


def test_current_reference_scope_preserves_history_and_matches_exports(monkeypatch):
    monkeypatch.setenv("API_URL", "https://reference-provider.example.test")
    get_settings.cache_clear()
    monkeypatch.setitem(app.dependency_overrides, require_admin,
                        lambda: {"account_id": "admin", "email": "admin@semagist.test", "role": "admin"})
    for provider, model, operation, tokens, cost in [
        ("reference", "chat-model", "chat", 100, 0.01),
        ("default", "chat-model", "chat", 50, None),
        ("reference", "embedding-model", "embedding", 20, 0.001),
        ("default", "embedding-model", "embedding", 30, 0.001),
        ("gateway", "chat-model", "chat", 900, None),
        ("alternate", "example/alternate-chat", "chat", 500, None),
    ]:
        record_usage(owner_id="researcher", provider=provider, model=model,
                     operation=operation, input_tokens=tokens, cost_usd=cost,
                     provider_endpoint='https://reference-provider.example.test' if provider=='default' else None)
    record_usage(owner_id='researcher',provider='default',model='chat-model',operation='chat',input_tokens=25)
    client = TestClient(app)
    response = client.get("/api/v1/admin/overview?range=7d")
    assert response.status_code == 200, response.text
    overview = response.json()
    assert overview["tokens"]["request_count"] == 4
    assert overview["tokens"]["total_tokens"] == 200
    assert {m["model"] for m in overview["tokens"]["by_model"]} == {"chat-model", "embedding-model"}
    assert overview["cost"]["unpriced_requests"] == 0
    assert sum(m["request_count"] for m in overview["tokens"]["by_operation"]) == 4
    assert sum(m["total_tokens"] for m in overview["tokens"]["by_role"]) == 200
    for query, expected in [("", 4), ("&model=embedding-model", 2),
                            ("&operation=embedding", 2), ("&scope=all", 7),
                            ("&owner_id=someone-else", 0)]:
        ov = client.get("/api/v1/admin/overview?range=7d" + query).json()
        requests = client.get("/api/v1/admin/requests?" + query.lstrip("&")).json()
        exported = client.get("/api/v1/admin/export/requests.csv?" + query.lstrip("&"))
        assert ov["tokens"]["request_count"] == requests["total"] == expected
        assert len(list(csv.DictReader(io.StringIO(exported.text)))) == expected
    historical = client.get("/api/v1/admin/overview?scope=all").json()
    chat_model = [m for m in historical["tokens"]["by_model"] if m["model"] == "chat-model"]
    assert {m["provider"] for m in chat_model} == {"reference", "gateway", "default"}
    assert get_connection().execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0] == 7
    assert client.get("/api/v1/admin/overview?scope=invalid").status_code == 422


def test_legacy_zero_estimates_are_unknown_but_billed_zero_is_valid(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, require_admin,
                        lambda: {"account_id": "admin", "email": "admin@semagist.test", "role": "admin"})
    record_usage(owner_id="researcher", operation="chat", provider="default", model="chat-model", cost_usd=0)
    record_usage(owner_id="researcher", operation="chat", provider="default", model="chat-model", cost_usd=0)
    with transaction() as conn:
        conn.execute("UPDATE usage_ledger SET cost_is_estimated=1 WHERE id=(SELECT MIN(id) FROM usage_ledger)")
    client = TestClient(app)
    overview = client.get("/api/v1/admin/overview").json()
    assert overview["cost"]["unpriced_requests"] == 1
    assert overview["cost"]["priced_requests"] == 1
    rows = client.get("/api/v1/admin/requests").json()["items"]
    assert rows[0]["cost_usd"] == 0
    assert rows[1]["cost_usd"] is None
    assert get_connection().execute("SELECT cost_usd FROM usage_ledger ORDER BY id").fetchone()[0] == 0
