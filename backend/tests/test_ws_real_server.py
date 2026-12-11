"""/ws against a real uvicorn subprocess (production dependency set): TestClient alone does not exercise
uvicorn's WebSocket implementation (the ``websockets`` package)."""

import asyncio
import contextlib
import datetime as dt
import json
import os
import socket
import subprocess
import sys
import time

import pytest
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus

from app import auth, db
from app.config import BACKEND_DIR
from tests.conftest import LOGIN


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path):
    """(port, token): uvicorn on a free localhost port with a tmp DB holding one paired device."""
    db_path = tmp_path / "assistant.db"
    conn = db.connect(db_path)
    db.migrate(conn)
    now = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)
    code = auth.create_pairing_code(conn, "pixel-8", now)
    _, token = auth.redeem_pairing_code(conn, code, None, now)
    conn.close()
    port = _free_port()
    env = {
        **os.environ,
        "ASSISTANT_DB_PATH": str(db_path),
        "ASSISTANT_RULES_DIR": str(tmp_path / "rules"),
        "ASSISTANT_TAILSCALE_LOGINS": LOGIN,
        "ASSISTANT_LOG_LEVEL": "WARNING",
    }
    log = (tmp_path / "uvicorn.log").open("w")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--ws-max-size",
            "65536",
        ],
        cwd=BACKEND_DIR,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("uvicorn did not start:\n" + (tmp_path / "uvicorn.log").read_text())
                time.sleep(0.1)
        yield port, token
    finally:
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(10)
        proc.kill()
        log.close()


HEADERS = {"Tailscale-User-Login": LOGIN}


def test_authenticate_and_get_auth_ok(server):
    port, token = server

    async def main():
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws", additional_headers=HEADERS) as ws:
            await ws.send(json.dumps({"type": "auth", "token": token}))
            return json.loads(await asyncio.wait_for(ws.recv(), 5))

    assert asyncio.run(main()) == {"type": "auth_ok", "device_id": 1}


def test_bad_token_closes_4401(server):
    port, _ = server

    async def main():
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws", additional_headers=HEADERS) as ws:
            await ws.send(json.dumps({"type": "auth", "token": "ast_nope"}))
            with pytest.raises(ConnectionClosed) as e:
                await asyncio.wait_for(ws.recv(), 5)
            return e.value.rcvd.code

    assert asyncio.run(main()) == 4401


@pytest.mark.parametrize("headers", [{}, {"Tailscale-User-Login": "intruder@example.com"}])
def test_handshake_without_the_right_identity_is_refused_with_403(server, headers):
    port, _ = server

    async def main():
        with pytest.raises(InvalidStatus) as e:
            async with websockets.connect(f"ws://127.0.0.1:{port}/ws", additional_headers=headers):
                pass
        return e.value.response.status_code

    assert asyncio.run(main()) == 403
