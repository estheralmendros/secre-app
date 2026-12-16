"""/ws through TestClient (the real uvicorn implementation is covered by test_ws_real_server.py)."""

import queue
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import auth
from app.api.ws import WsTimings
from tests.conftest import LOGIN, pair_device


def fast(app, **kw):
    app.state.ws_timings = WsTimings(**{"auth_timeout": 5, "ping_interval": 30, "recheck_interval": 60, **kw})


def log_rows(conn, n=1, timeout=3.0):
    """access_log rows of /ws; the row is written when the connection ends, slightly after the client."""
    end = time.monotonic() + timeout
    while True:
        rows = conn.execute(
            "SELECT device_id, login, method, path, status, close_code, duration_ms FROM access_log "
            "WHERE path='/ws' ORDER BY id"
        ).fetchall()
        if len(rows) >= n or time.monotonic() > end:
            return rows
        time.sleep(0.02)


def auth_ws(ws, token):
    ws.send_json({"type": "auth", "token": token})
    return ws.receive_json()


def test_valid_token_gets_auth_ok_then_receives_a_notification(paired_client, conn):
    app = paired_client.app
    with paired_client.websocket_connect("/ws") as ws:
        assert auth_ws(ws, paired_client.token) == {
            "type": "auth_ok",
            "device_id": paired_client.device["id"],
        }
        paired_client.portal.call(app.state.notifier.hub.broadcast, {"type": "notification", "title": "hola"})
        assert ws.receive_json() == {"type": "notification", "title": "hola"}
    assert app.state.notifier.hub is app.state.ws_hub


def test_access_log_row_for_a_normal_connection(paired_client, conn):
    with paired_client.websocket_connect("/ws") as ws:
        auth_ws(ws, paired_client.token)
    device_id, login, method, path, status, close_code, duration = log_rows(conn)[0]
    assert (device_id, login, method, path, status) == (paired_client.device["id"], LOGIN, "GET", "/ws", 101)
    assert close_code in (1000, 1005) and duration >= 0


@pytest.mark.parametrize("login", [None, "intruder@example.com"])
def test_refused_handshake_logs_403_without_close_code(app, conn, login):
    headers = {"Tailscale-User-Login": login} if login else {}
    with TestClient(app, headers=headers) as c, pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws"):
            pass
    rows = log_rows(conn)
    assert len(rows) == 1
    assert (rows[0][0], rows[0][2], rows[0][3], rows[0][4], rows[0][5]) == (None, "GET", "/ws", 403, None)
    assert app.state.ws_hub.__len__() == 0


def test_bad_token_closes_4401_and_logs_it(paired_client, conn):
    with paired_client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "token": "ast_nope"})
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
    assert e.value.code == 4401
    row = log_rows(conn)[0]
    assert (row[0], row[4], row[5]) == (None, 101, 4401)


@pytest.mark.parametrize(
    "message", [{"type": "hello"}, {"type": "auth"}, {"type": "auth", "token": 5}, "not json", b"\x00"]
)
def test_malformed_first_message_closes_4401(paired_client, message):
    with paired_client.websocket_connect("/ws") as ws:
        if isinstance(message, dict):
            ws.send_json(message)
        elif isinstance(message, bytes):
            ws.send_bytes(message)
        else:
            ws.send_text(message)
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
    assert e.value.code == 4401


def test_revoked_token_cannot_authenticate(paired_client, conn, clock):
    auth.revoke_device(conn, paired_client.device["id"], clock())
    with paired_client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "token": paired_client.token})
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
    assert e.value.code == 4401


def test_no_auth_message_within_the_window_closes_4401_and_logs_it(paired_client, conn):
    fast(paired_client.app, auth_timeout=0.2)
    with paired_client.websocket_connect("/ws") as ws:
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
    assert e.value.code == 4401
    row = log_rows(conn)[0]
    assert (row[0], row[4], row[5]) == (None, 101, 4401)
    assert row[6] >= 150  # connection lifetime


def test_server_pings_and_client_messages_after_auth_are_ignored(paired_client):
    fast(paired_client.app, ping_interval=0.15)
    with paired_client.websocket_connect("/ws") as ws:
        auth_ws(ws, paired_client.token)
        ws.send_json({"type": "whatever"})
        ws.send_text("garbage")
        assert ws.receive_json() == {"type": "ping"}
        assert ws.receive_json() == {"type": "ping"}


def test_revoking_the_device_closes_its_socket_with_4403(paired_client, conn, clock):
    app = paired_client.app
    other_device, other_token = pair_device(paired_client, conn, clock, "tablet")
    with paired_client.websocket_connect("/ws") as ws, paired_client.websocket_connect("/ws") as ws2:
        auth_ws(ws, paired_client.token)
        auth_ws(ws2, other_token)
        assert auth.revoke_device(
            conn, paired_client.device["id"], clock(), limiter=app.state.rate_limiter, hub=app.state.ws_hub
        )
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4403
        paired_client.portal.call(app.state.ws_hub.broadcast, {"type": "x"})
        assert ws2.receive_json() == {"type": "x"}  # the other device keeps working
    rows = log_rows(conn, 2)
    assert (paired_client.device["id"], 4403) in [(r[0], r[5]) for r in rows]
    assert other_device["id"] in [r[0] for r in rows]


def test_a_cli_revoke_is_caught_by_the_periodic_recheck(paired_client, conn, clock):
    fast(paired_client.app, recheck_interval=0.15)
    with paired_client.websocket_connect("/ws") as ws:
        auth_ws(ws, paired_client.token)
        auth.revoke_device(conn, paired_client.device["id"], clock())  # no hub: another process
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4403
    assert log_rows(conn)[0][5] == 4403


def test_recheck_leaves_active_devices_alone(paired_client):
    fast(paired_client.app, recheck_interval=0.1, ping_interval=0.35)
    with paired_client.websocket_connect("/ws") as ws:
        auth_ws(ws, paired_client.token)
        assert ws.receive_json() == {"type": "ping"}


def test_eleventh_socket_is_closed_with_1013_counting_unauthenticated_ones(paired_client, conn):
    hub = paired_client.app.state.ws_hub
    with paired_client.websocket_connect("/ws") as first:
        auth_ws(first, paired_client.token)
        # nine more sockets that never authenticate still count toward the cap
        stack = []
        try:
            for _ in range(9):
                cm = paired_client.websocket_connect("/ws")
                stack.append((cm, cm.__enter__()))
            assert len(hub) == 10
            with paired_client.websocket_connect("/ws") as extra, pytest.raises(WebSocketDisconnect) as e:
                extra.receive_json()
            assert e.value.code == 1013
        finally:
            for cm, _ in reversed(stack):
                cm.__exit__(None, None, None)
    rows = log_rows(conn, 11)
    assert 1013 in [r[5] for r in rows]


def test_hub_is_empty_after_connections_end(paired_client):
    with paired_client.websocket_connect("/ws") as ws:
        auth_ws(ws, paired_client.token)
    end = time.monotonic() + 3
    while len(paired_client.app.state.ws_hub) and time.monotonic() < end:
        time.sleep(0.02)
    assert len(paired_client.app.state.ws_hub) == 0


def test_notifier_notify_reaches_an_open_socket(paired_client):
    import httpx
    import respx

    app = paired_client.app
    with respx.mock:
        respx.post(app.state.settings.ntfy_url).mock(return_value=httpx.Response(200, json={"id": "m"}))
        with paired_client.websocket_connect("/ws") as ws:
            auth_ws(ws, paired_client.token)
            mid = paired_client.portal.call(
                lambda: app.state.notifier.notify("Hola", "Mundo", "low", ["sunny"], rule="r")
            )
            msg = ws.receive_json()
    assert mid == "m"
    assert msg["type"] == "notification" and msg["title"] == "Hola" and msg["rule"] == "r"


def test_service_limits_the_websocket_message_size():
    unit = (Path(__file__).resolve().parents[2] / "deploy" / "assistant.service").read_text()
    assert "--ws-max-size 65536" in unit
    real_server = Path(__file__).with_name("test_ws_real_server.py").read_text()
    assert '"--ws-max-size"' in real_server and '"65536"' in real_server


# --- `changed` messages (specs/mobile-app/prd.md S9) -----------------------------------------------------


def receive_within(ws, timeout):
    """``ws.receive_json()`` that fails instead of hanging when nothing arrives."""
    box: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: box.put(ws.receive_json()), daemon=True).start()
    try:
        return box.get(timeout=timeout)
    except queue.Empty:
        raise AssertionError("no WebSocket message received") from None


def until_changed(ws, topic, limit=10):
    """Read messages until a ``changed`` one lists ``topic``; return the topics seen on the way."""
    seen: set[str] = set()
    for _ in range(limit):
        message = receive_within(ws, 5.0)
        if message["type"] != "changed":
            continue
        assert message["ts"].endswith("Z") and message["topics"] == sorted(message["topics"])
        seen.update(message["topics"])
        if topic in message["topics"]:
            return seen
    raise AssertionError(f"no changed message with {topic!r}; saw {seen}")


@pytest.fixture
def feed_ws(paired_client):
    paired_client.app.state.changes.window_s = 0.05
    with paired_client.websocket_connect("/ws") as ws:
        auth_ws(ws, paired_client.token)
        yield paired_client, ws


def test_changed_after_a_list_put(feed_ws):
    c, ws = feed_ws
    assert c.put("/api/v1/lists/vip", json={"values": ["ana@ruiz.es"]}).status_code == 200
    assert "lists" in until_changed(ws, "lists")


def test_changed_after_a_list_value_post(feed_ws):
    c, ws = feed_ws
    r = c.post("/api/v1/lists/vip/values", json={"add": ["luis@x.es"]})
    assert r.status_code == 200, r.text
    assert "lists" in until_changed(ws, "lists")


def test_changed_after_a_rule_toggle(feed_ws):
    c, ws = feed_ws
    assert c.post("/api/v1/rules/ejemplo-buenos-dias/toggle").status_code == 200
    assert "rules" in until_changed(ws, "rules")


def test_changed_after_an_event_runs_a_rule(feed_ws):
    c, ws = feed_ws
    rule = "id: demo\nwhen: demo.ping\nthen:\n  - notify: {title: hola}\n"
    headers = {"Content-Type": "application/yaml"}
    assert c.put("/api/v1/rules/demo", content=rule.encode(), headers=headers).status_code == 201
    until_changed(ws, "rules")
    assert c.post("/api/v1/events", json={"type": "demo.ping"}).status_code == 202
    assert "runs" in until_changed(ws, "runs")


def test_changed_after_a_context_mode_put(feed_ws):
    c, ws = feed_ws
    assert c.put("/api/v1/context/mode", json={"mode": "casa"}).status_code == 200
    assert "context" in until_changed(ws, "context")
