"""Browser fixture provisioning must preserve the real authentication boundary."""
import secrets
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.app.core.config import get_settings
from backend.app.main import app
from scripts.browser_test_account import provision


def test_browser_fixture_refuses_regular_database():
    with pytest.raises(RuntimeError, match='disposable browser-test database'):
        provision('browser@semagist.test', secrets.token_urlsafe(24))


def test_browser_fixture_uses_real_login_and_keeps_anonymous_access_blocked(monkeypatch):
    with tempfile.TemporaryDirectory(prefix='semagist-sh-browser-') as directory:
        monkeypatch.setenv('DB_PATH', str(Path(directory) / 'fixture.db'))
        monkeypatch.setenv('AUTH_REQUIRED', 'true')
        get_settings.cache_clear()
        with TestClient(app) as client:
            password = secrets.token_urlsafe(24)
            provision('browser@semagist.test', password)
            assert client.get('/api/v1/account').status_code == 401
            assert client.post('/api/v1/auth/login', json={
                'email': 'browser@semagist.test', 'password': 'incorrect',
            }).status_code == 401
            response = client.post('/api/v1/auth/login', json={
                'email': 'browser@semagist.test', 'password': password,
            })
            assert response.status_code == 200
            session = response.json()
            assert session['user']['role'] == 'user'
            headers = {'Authorization': 'Bearer ' + session['token']}
            assert client.get('/api/v1/auth/me', headers=headers).json()['id'] == session['user']['id']
            assert client.get('/api/v1/account', headers=headers).json()['onboarded'] is True
            assert client.get('/api/v1/account').status_code == 401
