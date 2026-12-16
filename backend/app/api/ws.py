"""``/ws``: notifications to paired devices. Auth is the first message, never the URL (section 4).

Close codes are a public contract: 1013 over the socket cap, 4401 auth failed or timed out, 4403 device
revoked. The identity check already ran in the guard (a refused handshake is logged there).

Messages sent to authenticated sockets (public contract; clients must ignore unknown ``type``s and topics):

- ``{"type": "notification", ...}``: a pushed notification (including ``suppressed``, ``mode``, ``voice``).
- ``{"type": "changed", "ts": "2026-12-16T07:12:06Z", "topics": ["inbox", "runs"]}``: server state changed.
  ``topics`` is a sorted subset of ``app.changes.TOPICS`` (inbox, calendar, rules, runs, context, lists).
  At most one message per second (coalesced, see ``app/changes.py``). It is a hint to re-fetch what the
  client shows, never data."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

import anyio
from anyio import to_thread
from fastapi import APIRouter, WebSocket

from app import auth
from app.api.deps import db_slot
from app.api.guard import WS_PATH, write_access_log

log = logging.getLogger(__name__)
router = APIRouter()

WS_UNAUTHORIZED = 4401
WS_NO_STATUS = 1005
WS_ABNORMAL = 1006


@dataclass
class WsTimings:
    """Seconds. Tests replace ``app.state.ws_timings`` with small values."""

    auth_timeout: float = 5.0
    ping_interval: float = 30.0
    recheck_interval: float = 60.0


async def _db(app, func, *args):
    async with db_slot(app):
        return await to_thread.run_sync(_with_conn, app, func, *args)


def _with_conn(app, func, *args):
    with app.state.pool.connection() as conn:
        return func(conn, *args)


async def _wait_auth(ws: WebSocket, timeout: float) -> tuple[str | None, int | None]:
    """(token, disconnect code): the token of a valid auth message, else None (and the client's close code
    when it disconnected first)."""
    try:
        message = await asyncio.wait_for(ws.receive(), timeout)
    except TimeoutError:
        return None, None
    if message["type"] == "websocket.disconnect":
        return None, message.get("code", WS_NO_STATUS)
    try:
        data: Any = json.loads(message.get("text") or "")
    except ValueError:
        return None, None
    if isinstance(data, dict) and data.get("type") == "auth" and isinstance(data.get("token"), str):
        return data["token"], None
    return None, None


@router.websocket(WS_PATH)
async def websocket_endpoint(ws: WebSocket) -> None:
    app = ws.app
    hub = app.state.ws_hub
    timings: WsTimings = app.state.ws_timings
    started = time.monotonic()
    now = app.state.clock()
    login = (ws.headers.get("tailscale-user-login") or "").strip().lower() or None
    device: auth.Device | None = None
    close_code: int | None = None
    try:
        await ws.accept()
        if not hub.add(None, ws):
            close_code = 1013
            await ws.close(1013)
            return
        token, gone = await _wait_auth(ws, timings.auth_timeout)
        device = await _db(app, auth.lookup_token, token) if token else None
        if device is None:
            if gone is not None:
                close_code = gone
            else:
                close_code = WS_UNAUTHORIZED
                await ws.close(WS_UNAUTHORIZED)
            return
        hub.add(device.id, ws)
        await ws.send_json({"type": "auth_ok", "device_id": device.id})
        close_code = await _serve(ws, app, hub, timings, device)
    except Exception:  # client vanished mid-send, transport errors
        log.info("WebSocket ended abnormally", exc_info=True)
        close_code = close_code or WS_ABNORMAL
    finally:
        hub.remove(ws)
        close_code = hub.pop_close_code(ws) or close_code
        with anyio.CancelScope(shield=True):
            try:
                await _db(
                    app,
                    lambda conn: write_access_log(
                        conn,
                        now=now,
                        device_id=device.id if device else None,
                        login=login,
                        method="GET",
                        path=WS_PATH,
                        status=101,
                        close_code=close_code,
                        duration_ms=int((time.monotonic() - started) * 1000),
                        touch_device=device is not None,
                    ),
                )
            except Exception:
                log.exception("could not write the access log row")


async def _serve(ws: WebSocket, app, hub, timings: WsTimings, device: auth.Device) -> int:
    """Ping and re-check the device until the connection ends; returns the close code."""
    loop = asyncio.get_running_loop()
    next_ping = loop.time() + timings.ping_interval
    next_check = loop.time() + timings.recheck_interval
    while True:
        wait = max(0.0, min(next_ping, next_check) - loop.time())
        try:
            message = await asyncio.wait_for(ws.receive(), wait)
        except TimeoutError:
            message = None
        if message is not None and message["type"] == "websocket.disconnect":
            return message.get("code", WS_NO_STATUS)
        # any other client message after auth is ignored
        closed_with = hub.pop_close_code(ws)
        if closed_with is not None:
            return closed_with
        t = loop.time()
        if t >= next_check:
            next_check = t + timings.recheck_interval
            # A revoke through the CLI (another process) has no hub to close the socket: catch it here.
            if not await _db(app, auth.device_is_active, device.id):
                await ws.close(auth.WS_REVOKED)
                return auth.WS_REVOKED
        if t >= next_ping:
            next_ping = t + timings.ping_interval
            await ws.send_json({"type": "ping"})
