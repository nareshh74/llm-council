import os
from threading import Lock
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from backend import restart
from backend.main import app


@pytest.fixture
def restart_mocks(monkeypatch):
    spawn = Mock()
    shutdown = AsyncMock()
    monkeypatch.setattr(restart, "_spawn_detached", spawn)
    monkeypatch.setattr(restart, "_shutdown", shutdown)
    monkeypatch.setattr(restart, "_restart_lock", Lock())
    return spawn, shutdown


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "testclient"])
def test_restart_accepts_local_clients(host, restart_mocks):
    spawn, shutdown = restart_mocks
    with TestClient(app, base_url="http://localhost", client=(host, 50000)) as client:
        assert client.get("/").json()["pid"] == os.getpid()
        response = client.post("/api/restart", json={}, headers={"Origin": "http://localhost:5173"})

    assert response.status_code == 202
    assert response.json() == {"status": "restarting", "pid": os.getpid()}
    spawn.assert_called_once()
    shutdown.assert_awaited_once()


@pytest.mark.parametrize(
    "host, headers",
    [
        ("192.0.2.10", {}),
        ("127.0.0.1", {"Origin": "https://example.com"}),
        ("127.0.0.1", {"Host": "example.com"}),
    ],
)
def test_restart_rejects_nonlocal_requests(host, headers, restart_mocks):
    spawn, shutdown = restart_mocks
    with TestClient(app, base_url="http://localhost", client=(host, 50000)) as client:
        response = client.post("/api/restart", headers=headers)

    assert response.status_code == 403
    spawn.assert_not_called()
    shutdown.assert_not_awaited()


def test_duplicate_restart_does_not_spawn_again(restart_mocks):
    spawn, shutdown = restart_mocks
    with TestClient(app) as client:
        assert client.post("/api/restart").status_code == 202
        assert client.post("/api/restart").status_code == 409

    spawn.assert_called_once()
    shutdown.assert_awaited_once()


def test_failed_spawn_keeps_backend_running_and_allows_retry(restart_mocks):
    spawn, shutdown = restart_mocks
    spawn.side_effect = [OSError("cannot start helper"), None]
    with TestClient(app) as client:
        assert client.post("/api/restart").status_code == 503
        shutdown.assert_not_awaited()
        assert client.post("/api/restart").status_code == 202

    assert spawn.call_count == 2
    shutdown.assert_awaited_once()


@pytest.mark.parametrize("args", [["--host", "::1", "--port", "18001"], ["--host=::1", "--port=18001"]])
def test_restart_preserves_host_and_port(monkeypatch, restart_mocks, args):
    spawn, _ = restart_mocks
    monkeypatch.setattr(restart.sys, "argv", ["uvicorn", "backend.main:app", *args])
    with TestClient(app) as client:
        assert client.post("/api/restart").status_code == 202

    spawn.assert_called_once_with([
        restart.sys.executable, "-m", "backend.restart", str(os.getpid()), "::1", "18001",
    ])
    spawn.reset_mock()
    monkeypatch.setattr(restart, "_wait_for_exit", wait_for_exit := Mock())
    monkeypatch.setattr(restart, "_wait_for_port", wait_for_port := Mock())
    restart._replace_server(os.getpid(), "::1", 18001)

    wait_for_exit.assert_called_once_with(os.getpid())
    wait_for_port.assert_called_once_with("::1", 18001)
    spawn.assert_called_once_with([
        restart.sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "::1", "--port", "18001",
    ])
