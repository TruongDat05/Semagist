"""Isolate every test suite before importing application modules."""
import os
import tempfile

_test_root = tempfile.TemporaryDirectory(prefix="semagist-tests-")
os.environ["DB_PATH"] = os.path.join(_test_root.name, "tests.db")
os.environ["MOCK_PROVIDERS"] = "true"

from backend.tests.conftest import clean_test_db  # noqa: E402,F401


import pytest
import socket


@pytest.fixture(autouse=True)
def offline_socket_guard(monkeypatch):
    """HTTP mocks/ASGI are allowed; the offline suite cannot contact providers."""
    def denied(*args, **kwargs):
        raise AssertionError("Offline test attempted a network socket")
    monkeypatch.setattr(socket.socket,"connect",denied)
    monkeypatch.setattr(socket.socket,"connect_ex",denied)
