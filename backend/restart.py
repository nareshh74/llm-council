"""Restart a single-process local Uvicorn server from the UI."""

import argparse
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from threading import Lock

_root = Path(__file__).resolve().parents[1]
_startup_env = dict(os.environ)
_restart_lock = Lock()
_local_clients = {"127.0.0.1", "::1", "localhost", "testclient"}
_ui_origins = {"http://localhost:5173", "http://localhost:3000"}
_logger = logging.getLogger(__name__)


def _server_address():
    direct_launch = Path(sys.argv[0]).resolve() == _root / "backend" / "main.py"
    if direct_launch:
        return "0.0.0.0", 8001
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--host", default=_startup_env.get("UVICORN_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=_startup_env.get("UVICORN_PORT", "8001"))
    settings, _ = parser.parse_known_args(sys.argv[1:])
    return settings.host, settings.port


def _spawn_detached(command):
    if os.name == "nt":
        options = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    else:
        options = {"start_new_session": True}
    return subprocess.Popen(
        command, cwd=_root, env={**_startup_env, "PYTHONUTF8": "1"},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True, **options,
    )


def _wait_for_exit(pid):
    if os.name == "nt":
        import _winapi

        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OSError as error:
            if error.winerror == 87:
                return
            raise
        try:
            _winapi.WaitForSingleObject(handle, _winapi.INFINITE)
        finally:
            _winapi.CloseHandle(handle)
        return

    if hasattr(os, "pidfd_open"):
        import select

        try:
            descriptor = os.pidfd_open(pid)
        except ProcessLookupError:
            return
        except OSError:
            pass
        else:
            try:
                select.select([descriptor], [], [])
            finally:
                os.close(descriptor)
            return

    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)


def _wait_for_port(host, port):
    family, kind, protocol, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0]
    deadline = time.monotonic() + 10
    while True:
        with socket.socket(family, kind, protocol) as probe:
            if os.name != "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(address)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise
        time.sleep(0.1)


def _replace_server(pid, host, port):
    _wait_for_exit(pid)
    _wait_for_port(host, port)
    _spawn_detached([sys.executable, "-m", "uvicorn", "backend.main:app", "--host", host, "--port", str(port)])


async def _shutdown():
    signal.raise_signal(signal.SIGTERM)


def _create_router():
    from fastapi import APIRouter, HTTPException, Request
    from starlette.background import BackgroundTask
    from starlette.responses import JSONResponse

    router = APIRouter()

    @router.post("/api/restart", status_code=202)
    async def restart_council(request: Request):
        origin = request.headers.get("origin")
        client = request.client.host if request.client else None
        hostname = request.url.hostname
        if (
            client not in _local_clients
            or (hostname not in _local_clients and (client, hostname) != ("testclient", "testserver"))
            or (origin is not None and origin not in _ui_origins and origin != str(request.base_url).rstrip("/"))
        ):
            raise HTTPException(403, "Council can only be restarted from the local UI or loopback.")
        if not _restart_lock.acquire(blocking=False):
            raise HTTPException(409, "Council is already restarting.")

        pid = os.getpid()
        try:
            host, port = _server_address()
            _spawn_detached([sys.executable, "-m", "backend.restart", str(pid), host, str(port)])
        except OSError as error:
            _restart_lock.release()
            _logger.exception("Could not start Council restart helper")
            raise HTTPException(503, "Could not start the Council restart helper.") from error

        return JSONResponse({"status": "restarting", "pid": pid}, status_code=202, background=BackgroundTask(_shutdown))

    return router


if __name__ == "__main__":
    _replace_server(int(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
else:
    router = _create_router()
