import os
import shutil
import subprocess
import sys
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
@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://127.0.0.1:5173", "http://127.0.0.1:3000"])
def test_restart_accepts_local_clients(host, origin, restart_mocks):
    spawn, shutdown = restart_mocks
    with TestClient(app, base_url="http://localhost", client=(host, 50000)) as client:
        assert client.get("/").json()["pid"] == os.getpid()
        response = client.post("/api/restart", json={}, headers={"Origin": origin})

    assert response.status_code == 202
    assert response.headers["connection"] == "close"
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


@pytest.mark.parametrize("error", [OSError, ValueError])
def test_failed_spawn_keeps_backend_running_and_allows_retry(restart_mocks, error):
    spawn, shutdown = restart_mocks
    spawn.side_effect = [error("cannot start helper"), None]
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


@pytest.mark.parametrize("args", [["--port"], ["--port", "invalid"]])
def test_malformed_port_falls_back_to_default(monkeypatch, args):
    monkeypatch.setattr(restart.sys, "argv", ["uvicorn", *args])
    monkeypatch.setattr(restart, "_startup_env", {})
    assert restart._server_address() == ("127.0.0.1", 8001)


def test_restart_reloads_dotenv_after_config_first_import(tmp_path, monkeypatch):
    backend = tmp_path / "backend"
    backend.mkdir()
    for name in ("config.py", "restart.py"):
        shutil.copyfile(restart._root / "backend" / name, backend / name)
    (tmp_path / ".env").write_text("COUNCIL_DATA_DIR=old-data\n", encoding="utf-8")
    monkeypatch.delenv("COUNCIL_DATA_DIR", raising=False)
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    subprocess.run(
        [sys.executable, "-c", """
import sys
from pathlib import Path
from backend import config, restart

assert config.DATA_DIR == 'old-data'
Path('.env').write_text('COUNCIL_DATA_DIR=new-data\\n', encoding='utf-8')
with restart._spawn_detached([
    sys.executable, '-c',
    'from backend.config import DATA_DIR; assert DATA_DIR == \"new-data\", DATA_DIR',
]) as replacement:
    assert replacement.wait(timeout=5) == 0
"""],
        cwd=tmp_path, check=True, timeout=15,
    )
