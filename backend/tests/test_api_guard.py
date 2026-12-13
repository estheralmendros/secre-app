"""The request pipeline (api/guard.py): identity, token, rate limit, body cap, access log.

``PROTECTED`` is the route list of the matrix: the guard answers before routing, so routes may be listed
before they exist. Add every new token-protected route here."""

import asyncio
import dataclasses
import sqlite3

import pytest
from fastapi import APIRouter, Depends, Request
from fastapi.testclient import TestClient

from app import auth
from app.api.deps import require_device
from app.api.guard import write_access_log
from app.main import create_app
from tests.conftest import LOGIN, direct_headers, pair_device
from tests.test_ws import log_rows

PROTECTED = [
    ("GET", "/api/v1/devices"),
    ("DELETE", "/api/v1/devices/999"),  # unknown id: a real id would revoke the caller
    ("POST", "/api/v1/events"),
    ("GET", "/api/v1/lists"),
    ("GET", "/api/v1/lists/vip"),
    ("PUT", "/api/v1/lists/vip"),
    ("GET", "/api/v1/rules"),
    ("PUT", "/api/v1/rules/some-rule"),
    ("POST", "/api/v1/rules/some-rule/toggle"),
    ("GET", "/api/v1/runs"),
    ("GET", "/api/v1/inbox"),
    ("GET", "/api/v1/email/status"),
    ("GET", "/api/v1/calendar/today"),
    ("GET", "/api/v1/calendar/free-slots"),
    ("GET", "/api/v1/calendar/status"),
    ("GET", "/api/v1/search?q=x"),
    ("GET", "/api/v1/search/files/1"),
    ("GET", "/api/v1/search/status"),
    ("GET", "/api/v1/does-not-exist"),
]
IDENTITY_ONLY = [("POST", "/api/v1/auth/pair")]
PUBLIC = ("GET", "/api/health")
ALL_BUT_PUBLIC = PROTECTED + IDENTITY_ONLY


def rows(conn, where="1=1"):
    return conn.execute(
        f"SELECT ts, device_id, login, method, path, status, close_code, duration_ms "
        f"FROM access_log WHERE {where} ORDER BY id"
    ).fetchall()


def req(client, method, path, **kw):
    return client.request(method, path, **kw)


# --- 403 identity --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path"), ALL_BUT_PUBLIC)
def test_missing_identity_header_is_403(client, method, path):
    r = req(client, method, path, headers={"Tailscale-User-Login": ""})
    assert r.status_code == 403
    err = r.json()["error"]
    assert err["code"] == "FORBIDDEN_IDENTITY"
    assert err["message"] == "Acceso no permitido para esta identidad de Tailscale."


@pytest.mark.parametrize(("method", "path"), ALL_BUT_PUBLIC)
def test_missing_identity_header_entirely_is_403(app, method, path):
    with TestClient(app) as c:
        assert req(c, method, path).status_code == 403


@pytest.mark.parametrize(("method", "path"), ALL_BUT_PUBLIC)
def test_login_outside_the_allowlist_is_403_even_with_a_valid_token(paired_client, method, path):
    r = req(paired_client, method, path, headers={"Tailscale-User-Login": "intruder@example.com"})
    assert r.status_code == 403


def test_identity_is_compared_lowercased(app, clock, conn):
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN.upper()}) as c:
        assert c.post("/api/v1/auth/pair", json={"code": "AAAA-AAAA"}).status_code == 400


# --- health --------------------------------------------------------------------------------------------


def test_health_is_public_and_not_logged(app, conn):
    with TestClient(app) as c:  # no identity header, no token
        r = c.get(PUBLIC[1])
    assert r.status_code not in (401, 403, 429)  # 404 until slice 3 adds the route, then 200
    assert rows(conn) == []


# --- 401 -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_no_token_unknown_token_and_revoked_token_all_get_the_same_401(client, conn, clock, method, path):
    _, token = pair_device(client, conn, clock)
    auth.revoke_device(conn, 1, clock())
    bodies = []
    for headers in (
        {},
        {"Authorization": "Bearer ast_unknown"},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer"},
        {"Authorization": f"Bearer {token}"},  # revoked
    ):
        r = req(client, method, path, headers=headers)
        assert r.status_code == 401, headers
        bodies.append(r.json())
    assert all(b == bodies[0] for b in bodies)
    assert bodies[0]["error"]["code"] == "UNAUTHORIZED"
    assert bodies[0]["error"]["message"] == "Token de dispositivo no válido o revocado."


def test_bearer_scheme_is_case_insensitive(paired_client):
    probe(paired_client.app)
    r = paired_client.get("/probe/device", headers={"Authorization": f"bearer {paired_client.token}"})
    assert r.status_code == 200


# --- 429 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_exceeding_the_bucket_is_429_with_retry_after_and_other_devices_are_unaffected(
    paired_client, conn, clock, method, path
):
    paired_client.app.state.rate_limiter = auth.RateLimiter(per_minute=60, burst=2)
    for _ in range(2):
        assert req(paired_client, method, path).status_code != 429
    r = req(paired_client, method, path)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r.headers["retry-after"]) >= 1
    _, other = pair_device(paired_client, conn, clock, "tablet")  # pairing is not rate limited
    assert req(paired_client, method, path, headers={"Authorization": f"Bearer {other}"}).status_code != 429
    clock.advance(seconds=2)
    assert req(paired_client, method, path).status_code != 429  # refilled


def test_pair_and_unauthenticated_requests_do_not_consume_tokens(client):
    client.app.state.rate_limiter = auth.RateLimiter(60, 1)
    for _ in range(5):
        assert client.post("/api/v1/auth/pair", json={"code": "AAAA-AAAA"}).status_code == 400
        assert client.get("/api/v1/devices").status_code == 401


# --- 413 ---------------------------------------------------------------------------------------------


def probe(app):
    if getattr(app.state, "probed", False):
        return
    app.state.probed = True
    r = APIRouter()

    @r.get("/probe/device")
    def device(d=Depends(require_device)):
        return {"id": d.id}

    @r.post("/probe/echo")
    async def echo(request: Request):
        return {"size": len(await request.body())}

    app.include_router(r)


def test_body_over_256kb_is_413_before_reading_it(paired_client):
    r = paired_client.post("/api/v1/events", content=b"x" * (256 * 1024 + 1))
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "BODY_TOO_LARGE"


def test_413_is_decided_from_content_length_without_reading_the_body(paired_client):
    # The announced length is enough: the body below is never consumed by the (nonexistent) route.
    r = paired_client.post("/api/v1/events", headers={"Content-Length": str(256 * 1024 + 1)}, content=b"")
    assert r.status_code == 413


def test_streamed_body_over_the_cap_is_413_too(paired_client):
    probe(paired_client.app)

    def chunks():
        for _ in range(5):
            yield b"x" * (64 * 1024)

    r = paired_client.post("/probe/echo", content=chunks())  # chunked, no Content-Length
    assert r.status_code == 413 and r.json()["error"]["code"] == "BODY_TOO_LARGE"


def test_body_of_exactly_256kb_is_accepted(paired_client):
    probe(paired_client.app)
    assert paired_client.post("/probe/echo", content=b"x" * (256 * 1024)).json() == {"size": 256 * 1024}


def test_auth_is_checked_before_the_body_size(client):
    assert client.post("/api/v1/events", content=b"x" * (256 * 1024 + 1)).status_code == 401


def test_pair_endpoint_has_the_cap_too(client):
    assert client.post("/api/v1/auth/pair", content=b"x" * (256 * 1024 + 1)).status_code == 413


# --- device in scope, access log, last_seen ---------------------------------------------------------------


def test_the_authenticated_device_is_in_the_scope_state(paired_client):
    probe(paired_client.app)
    assert paired_client.get("/probe/device").json() == {"id": paired_client.device["id"]}


def test_every_non_health_request_is_logged_without_the_query_string(paired_client, conn, clock):
    paired_client.get("/api/v1/devices?token=secret&x=1")
    row = rows(conn, "path='/api/v1/devices'")[0]
    ts, device_id, login, method, path, status, close_code, duration = row
    assert (ts, device_id, login, method, status, close_code) == (
        "2026-12-09T07:00:00Z",
        paired_client.device["id"],
        LOGIN,
        "GET",
        200,
        None,
    )
    assert path == "/api/v1/devices" and duration >= 0
    assert "secret" not in repr(rows(conn))


def test_rejections_are_logged_too(client, conn, clock):
    client.get("/api/v1/devices")  # 401
    client.get("/api/v1/devices", headers={"Tailscale-User-Login": "Intruder@Example.com"})  # 403
    assert [(r[1], r[2], r[5]) for r in rows(conn)] == [
        (None, LOGIN, 401),
        (None, "intruder@example.com", 403),
    ]


def test_rate_limited_response_is_logged_with_its_device(paired_client, conn):
    paired_client.app.state.rate_limiter = auth.RateLimiter(60, 1)
    paired_client.get("/api/v1/devices")
    paired_client.get("/api/v1/devices")
    assert [(r[1], r[5]) for r in rows(conn, "path='/api/v1/devices'")] == [
        (paired_client.device["id"], 200),
        (paired_client.device["id"], 429),
    ]


def test_pair_is_logged_without_a_device(client, conn, clock):
    pair_device(client, conn, clock)
    assert [(r[1], r[3], r[4], r[5]) for r in rows(conn)] == [(None, "POST", "/api/v1/auth/pair", 201)]


def test_unhandled_error_is_logged_as_500(paired_client, conn):
    probe(paired_client.app)

    @paired_client.app.get("/probe/boom")
    def boom():
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):  # TestClient re-raises what ServerErrorMiddleware re-raised
        paired_client.get("/probe/boom")
    assert rows(conn, "path='/probe/boom'")[0][5] == 500


def test_last_seen_is_updated_at_most_once_per_minute(paired_client, conn, clock):
    def last_seen():
        return conn.execute("SELECT last_seen FROM devices").fetchone()[0]

    assert last_seen() is None
    paired_client.get("/api/v1/devices")
    assert last_seen() == "2026-12-09T07:00:00Z"
    clock.advance(seconds=59)
    paired_client.get("/api/v1/devices")
    assert last_seen() == "2026-12-09T07:00:00Z"
    clock.advance(seconds=1)
    paired_client.get("/api/v1/devices")
    assert last_seen() == "2026-12-09T07:01:00Z"


def test_guard_works_with_a_custom_rate_in_settings(settings, clock):
    app = create_app(dataclasses.replace(settings, rate_per_minute=6, rate_burst=7), clock=clock)
    assert (app.state.rate_limiter.rate, app.state.rate_limiter.burst) == (0.1, 7.0)


def test_refused_request_is_logged_before_the_response_is_sent(app, settings):
    """If the row were written after the response, a lifespan shutdown could close the pool first."""
    seen: list[int] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            c = sqlite3.connect(settings.db_path)
            seen.append(c.execute("SELECT COUNT(*) FROM access_log").fetchone()[0])
            c.close()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": "/api/v1/devices",
        "raw_path": b"/api/v1/devices",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"tailscale-user-login", b"intruder@example.com")],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 443),
    }
    asyncio.run(app(scope, receive, send))
    assert seen == [1]


def test_access_log_row_and_last_seen_are_written_atomically(conn, clock, monkeypatch):
    headers = direct_headers(conn, clock)
    device_id = conn.execute("SELECT id FROM devices").fetchone()[0]

    def boom(*a, **kw):
        raise RuntimeError("disk full")

    monkeypatch.setattr(auth, "touch_last_seen", boom)
    with pytest.raises(RuntimeError):
        write_access_log(
            conn,
            now=clock(),
            device_id=device_id,
            login=headers["Tailscale-User-Login"],
            method="GET",
            path="/x",
            status=200,
            duration_ms=1,
            touch_device=True,
        )
    assert conn.execute("SELECT COUNT(*) FROM access_log").fetchone()[0] == 0


def test_a_websocket_session_touches_last_seen_of_its_device(paired_client, conn, clock):
    conn.execute("UPDATE devices SET last_seen=NULL")
    with paired_client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "token": paired_client.token})
        ws.receive_json()
    assert log_rows(conn)
    assert conn.execute("SELECT last_seen FROM devices").fetchone()[0] == "2026-12-09T07:00:00Z"
