"""Request pipeline as a pure ASGI middleware (prd core-platform, section 3).

For every HTTP request and WebSocket upgrade:

1. ``GET /api/health`` is public: no identity, no token, no access log row.
2. ``Tailscale-User-Login`` must be in the allowlist, else 403 FORBIDDEN_IDENTITY.
3. ``POST /api/v1/auth/pair`` and ``/ws`` skip the token and the rate limit (``/ws`` authenticates with its
   first message, see ws.py, which also writes that connection's access log row).
4. Anything else needs ``Authorization: Bearer <token>`` of an active device, else 401 UNAUTHORIZED.
   Exception: ``GET /api/v1/search/files/<id>`` without an Authorization header but with ``sig`` in the
   query authenticates through a signed link (``app.search.links``); the signature is no credential
   anywhere else.
5. Per-device token bucket, else 429 RATE_LIMITED with Retry-After.
6. A body over 256 KB gets 413 BODY_TOO_LARGE before it is read.
7. The ``Device`` goes into ``scope["state"]["device"]`` (``deps.require_device``).
8. After the response, one access_log row; ``devices.last_seen`` is touched at most once per 60 s.

Database work runs in a worker thread with a pooled connection, after waiting for ``db_slot``."""

from __future__ import annotations

import datetime as dt
import logging
import math
import re
import sqlite3
import time
from urllib.parse import parse_qs

from anyio import to_thread
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import auth, db
from app.api.deps import UNAUTHORIZED_MESSAGE, db_slot
from app.api.errors import envelope
from app.search import links
from app.timeutil import iso_utc

log = logging.getLogger(__name__)

HEALTH_PATH = "/api/health"
PAIR_PATH = "/api/v1/auth/pair"
WS_PATH = "/ws"
MAX_BODY_BYTES = 256 * 1024
FORBIDDEN_MESSAGE = "Acceso no permitido para esta identidad de Tailscale."
RATE_LIMITED_MESSAGE = "Demasiadas peticiones. Inténtalo de nuevo en unos segundos."
TOO_LARGE_MESSAGE = "La petición supera el tamaño máximo permitido"
FILE_LINK_RE = re.compile(r"^/api/v1/search/files/([0-9]+)$")
INVALID_LINK_MESSAGE = "El enlace del documento no es válido o ha caducado. Vuelve a buscar."


def write_access_log(
    conn: sqlite3.Connection,
    *,
    now: dt.datetime,
    device_id: int | None,
    login: str | None,
    method: str,
    path: str,
    status: int,
    duration_ms: int,
    close_code: int | None = None,
    touch_device: bool = False,
) -> None:
    """One access_log row (path without query string); optionally also ``devices.last_seen``."""
    with db.transaction(conn):  # one commit for both writes
        conn.execute(
            "INSERT INTO access_log (ts, device_id, login, method, path, status, close_code, duration_ms) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (iso_utc(now), device_id, login, method, path, status, close_code, duration_ms),
        )
        if touch_device and device_id is not None:
            auth.touch_last_seen(conn, device_id, now)


def _bearer(headers: Headers) -> str | None:
    value = headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    token = token.strip()
    return token if scheme.lower() == "bearer" and token else None


class ApiGuardMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app
        self._last_touch: dict[int, dt.datetime] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        is_ws = scope["type"] == "websocket"
        method = "GET" if is_ws else scope["method"]
        if not is_ws and method == "GET" and path == HEALTH_PATH:
            await self.app(scope, receive, send)
            return

        app = scope["app"]
        started = time.monotonic()
        now = app.state.clock()
        headers = Headers(scope=scope)
        login = (headers.get("tailscale-user-login") or "").strip().lower() or None
        device: auth.Device | None = None
        status = 500

        async def record(close_code: int | None = None) -> None:
            await self._log(
                scope,
                now,
                device,
                login,
                method,
                path,
                status,
                int((time.monotonic() - started) * 1000),
                close_code,
            )

        async def refuse(code: int, error: str, message: str, extra: dict[str, str] | None = None) -> None:
            nonlocal status
            status = code
            # Log first: once the response is sent the client (or a test) may end the app and close the pool.
            await record()
            if is_ws:
                await send({"type": "websocket.close", "code": 1008})
            else:
                response = JSONResponse(envelope(error, message), status_code=code, headers=extra)
                await response(scope, receive, send)

        if login is None or login not in app.state.settings.tailscale_logins:
            await refuse(403, "FORBIDDEN_IDENTITY", FORBIDDEN_MESSAGE)
            return
        if is_ws:
            await self.app(scope, receive, send)  # ws.py authenticates and logs the connection
            return

        if not (method == "POST" and path == PAIR_PATH):
            link = FILE_LINK_RE.match(path) if method == "GET" and "authorization" not in headers else None
            if link is not None and "sig=" in scope.get("query_string", b"").decode("latin-1"):
                device = await self._lookup_link(app, int(link.group(1)), scope, now)
                if device is None:
                    await refuse(401, "UNAUTHORIZED", INVALID_LINK_MESSAGE)
                    return
            else:
                token = _bearer(headers)
                device = await self._lookup(app, token) if token else None
                if device is None:
                    await refuse(401, "UNAUTHORIZED", UNAUTHORIZED_MESSAGE)
                    return
            retry_after = app.state.rate_limiter.check(device.id, now)
            if retry_after > 0:
                await refuse(
                    429,
                    "RATE_LIMITED",
                    RATE_LIMITED_MESSAGE,
                    {"Retry-After": str(max(1, math.ceil(retry_after)))},
                )
                return

        length = headers.get("content-length")
        if length is not None and length.isdecimal() and int(length) > MAX_BODY_BYTES:
            await refuse(413, "BODY_TOO_LARGE", TOO_LARGE_MESSAGE)
            return

        received = 0

        async def capped_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_BODY_BYTES:
                    raise HTTPException(413, TOO_LARGE_MESSAGE)  # errors.py maps 413 to BODY_TOO_LARGE
            return message

        async def capture_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        scope.setdefault("state", {})["device"] = device
        try:
            await self.app(scope, capped_receive, capture_send)
        finally:
            await record()

    @staticmethod
    async def _lookup(app, token: str) -> auth.Device | None:
        async with db_slot(app):
            return await to_thread.run_sync(ApiGuardMiddleware._lookup_sync, app, token)

    @staticmethod
    async def _lookup_link(app, doc_id: int, scope: Scope, now: dt.datetime) -> auth.Device | None:
        """The device of a valid, unexpired signed document link, if it is still active."""
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        try:
            device_id, exp = int(query["d"][0]), int(query["exp"][0])
            sig = query["sig"][0]
        except (KeyError, IndexError, ValueError):
            return None
        if not links.verify_file_link(app.state.file_link_key, doc_id, device_id, exp, sig, now):
            return None
        async with db_slot(app):
            return await to_thread.run_sync(ApiGuardMiddleware._link_device_sync, app, device_id)

    @staticmethod
    def _link_device_sync(app, device_id: int) -> auth.Device | None:
        with app.state.pool.connection() as conn:
            return auth.get_device(conn, device_id) if auth.device_is_active(conn, device_id) else None

    @staticmethod
    def _lookup_sync(app, token: str) -> auth.Device | None:
        with app.state.pool.connection() as conn:
            return auth.lookup_token(conn, token)

    async def _log(self, scope, now, device, login, method, path, status, duration_ms, close_code) -> None:
        app = scope["app"]
        touch = False
        if device is not None:
            last = self._last_touch.get(device.id)
            if last is None or now - last >= auth.LAST_SEEN_INTERVAL:
                self._last_touch[device.id] = now
                touch = True
        try:
            async with db_slot(app):
                await to_thread.run_sync(
                    self._log_sync,
                    app,
                    now,
                    device,
                    login,
                    method,
                    path,
                    status,
                    duration_ms,
                    close_code,
                    touch,
                )
        except Exception:
            log.exception("could not write the access log row")

    @staticmethod
    def _log_sync(app, now, device, login, method, path, status, duration_ms, close_code, touch) -> None:
        with app.state.pool.connection() as conn:
            write_access_log(
                conn,
                now=now,
                device_id=device.id if device else None,
                login=login,
                method=method,
                path=path,
                status=status,
                duration_ms=duration_ms,
                close_code=close_code,
                touch_device=touch,
            )
