"""NtfyClient (respx), WsHub and Notifier."""

import asyncio
import json
import logging

import httpx
import pytest
import respx

from app.context.service import ModePolicy
from app.notifier import (
    MAX_SOCKETS,
    Notifier,
    NotifyError,
    NotifyRecord,
    NtfyClient,
    WsHub,
    record_notifications,
)
from tests.conftest import FakeClock

URL = "http://ntfy.test"


class FakeWs:
    def __init__(self, fail=False, on_close=None):
        self.sent, self.closed, self.fail, self.on_close = [], [], fail, on_close

    async def send_json(self, message):
        if self.fail:
            raise RuntimeError("gone")
        self.sent.append(message)

    async def close(self, code=1000):
        self.closed.append(code)
        if self.on_close:
            self.on_close()


def _ntfy(token="tk_secret"):
    return NtfyClient(URL, token, "asistente", httpx.AsyncClient())


def run(coro):
    return asyncio.run(coro)


@respx.mock
def test_publish_sends_json_with_bearer_and_returns_the_id():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "abc123"}))
    mid = run(_ntfy().publish("Buenos días", "Son las 08:00.", "low", ["sunny"]))
    assert mid == "abc123"
    req = route.calls.last.request
    assert req.headers["authorization"] == "Bearer tk_secret"
    assert json.loads(req.content) == {
        "topic": "asistente",
        "title": "Buenos días",
        "message": "Son las 08:00.",
        "priority": 2,
        "tags": ["sunny"],
    }


@respx.mock
def test_publish_topic_override_and_default_priority():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    run(_ntfy().publish("t", "b", topic="otro"))
    assert json.loads(route.calls.last.request.content)["topic"] == "otro"
    assert json.loads(route.calls.last.request.content)["priority"] == 3


@respx.mock
def test_publish_without_token_sends_no_authorization():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    run(_ntfy(token="").publish("t", "b"))
    assert "authorization" not in route.calls.last.request.headers


@respx.mock
def test_publish_uses_a_10_second_timeout():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    run(_ntfy().publish("t", "b"))
    assert route.calls.last.request.extensions["timeout"]["read"] == 10.0


@respx.mock
def test_publish_500_raises_notify_error_without_the_token():
    respx.post(URL).mock(return_value=httpx.Response(500, text="boom"))
    with pytest.raises(NotifyError) as e:
        run(_ntfy().publish("t", "b"))
    assert "500" in str(e.value) and "tk_secret" not in str(e.value)


@respx.mock
def test_publish_transport_error_raises_notify_error():
    respx.post(URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(NotifyError, match="ConnectTimeout"):
        run(_ntfy().publish("t", "b"))


@respx.mock
def test_publish_rejects_an_unknown_priority_and_a_reply_without_id():
    respx.post(URL).mock(return_value=httpx.Response(200, json={"nope": 1}))
    with pytest.raises(ValueError):
        run(_ntfy().publish("t", "b", priority="loud"))
    with pytest.raises(NotifyError):
        run(_ntfy().publish("t", "b"))


def test_hub_broadcast_reaches_authenticated_sockets_only_and_drops_failures():
    hub = WsHub()
    ok, pending, bad = FakeWs(), FakeWs(), FakeWs(fail=True)
    hub.add(1, ok)
    hub.add(None, pending)
    hub.add(2, bad)
    run(hub.broadcast({"type": "x"}))
    assert ok.sent == [{"type": "x"}] and pending.sent == [] and bad.sent == []
    assert len(hub) == 2  # the failing socket was dropped


def test_hub_cap_counts_unauthenticated_sockets():
    hub = WsHub()
    sockets = [FakeWs() for _ in range(MAX_SOCKETS)]
    assert all(hub.add(None, ws) for ws in sockets)
    assert hub.add(None, FakeWs()) is False
    assert hub.add(5, sockets[0]) is True  # promoting an existing socket is not a new one
    hub.remove(sockets[1])
    assert hub.add(None, FakeWs()) is True


def test_hub_close_device_closes_only_that_device():
    hub = WsHub()
    a1, a2, b = FakeWs(), FakeWs(), FakeWs()
    hub.add(1, a1)
    hub.add(1, a2)
    hub.add(2, b)
    run(hub.close_device(1, 4403))
    assert a1.closed == [4403] and a2.closed == [4403] and b.closed == []
    assert hub.pop_close_code(a1) == 4403 and hub.pop_close_code(a1) is None


def _notifier(ntfy=None):
    hub = WsHub()
    ws = FakeWs()
    hub.add(1, ws)
    return Notifier(ntfy or _ntfy(), hub, FakeClock()), ws


@respx.mock
def test_notify_publishes_and_broadcasts_the_notification():
    respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "m1"}))
    notifier, ws = _notifier()
    assert run(notifier.notify("Buenos días", "Son las 08:00.", "low", ["sunny"], rule="r")) == "m1"
    assert ws.sent == [
        {
            "type": "notification",
            "ts": "2026-12-09T07:00:00Z",
            "rule": "r",
            "title": "Buenos días",
            "body": "Son las 08:00.",
            "priority": "low",
            "tags": ["sunny"],
            "suppressed": False,
        }
    ]


@respx.mock
def test_notify_broadcasts_even_if_ntfy_fails_then_raises():
    respx.post(URL).mock(return_value=httpx.Response(500))
    notifier, ws = _notifier()
    with pytest.raises(NotifyError):
        run(notifier.notify("t", "b"))
    assert len(ws.sent) == 1 and ws.sent[0]["rule"] is None


@respx.mock
def test_alert_is_high_priority_warning_without_rule():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "m"}))
    notifier, ws = _notifier()
    run(notifier.alert("Copia fallida", "detalle"))
    sent = json.loads(route.calls.last.request.content)
    assert sent["priority"] == 4 and sent["tags"] == ["warning"]
    assert ws.sent[0]["rule"] is None and ws.sent[0]["priority"] == "high"


@respx.mock
def test_alert_swallows_failures_and_logs_at_error(caplog):
    respx.post(URL).mock(return_value=httpx.Response(500))
    notifier, ws = _notifier()
    with caplog.at_level(logging.ERROR, logger="app.notifier"):
        run(notifier.alert("Copia fallida", "detalle"))  # does not raise
    assert [r.levelname for r in caplog.records] == ["ERROR"]
    assert "tk_secret" not in caplog.text
    assert len(ws.sent) == 1


def test_a_socket_that_fails_a_broadcast_is_closed_with_1011():
    hub = WsHub()
    bad, good = FakeWs(fail=True), FakeWs()
    hub.add(1, bad)
    hub.add(1, good)
    asyncio.run(hub.broadcast({"type": "notification"}))
    assert bad.closed == [1011] and good.closed == []
    assert len(hub) == 1
    assert hub.pop_close_code(bad) == 1011  # ws.py _serve then ends with this code


def test_close_device_skips_sockets_that_already_left_the_hub():
    hub = WsHub()
    second = FakeWs()
    first = FakeWs(on_close=lambda: hub.remove(second))
    hub.add(1, first)
    hub.add(1, second)
    asyncio.run(hub.close_device(1, 4403))
    assert first.closed == [4403]
    assert second.closed == [] and hub.pop_close_code(second) is None


def test_close_device_threadsafe_keeps_a_reference_to_its_task():
    hub = WsHub()
    hub.add(1, FakeWs())

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        hub.close_device_threadsafe(1, 4403)  # on the loop thread: create_task path
        assert len(hub._tasks) == 1
        await asyncio.sleep(0.01)
        assert len(hub._tasks) == 0

    asyncio.run(go())


# --- mode policy (prd2 section 2) --------------------------------------------------------------------


def _policied(policy, ntfy=None):
    hub = WsHub()
    ws = FakeWs()
    hub.add(1, ws)
    return Notifier(ntfy or _ntfy(), hub, FakeClock(), mode_policy=policy), ws


DND = ModePolicy("no-molestar", "high")


@respx.mock
def test_a_low_priority_notify_in_a_mode_is_not_pushed_but_broadcast_as_suppressed():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "m1"}))
    notifier, ws = _policied(lambda now: DND)
    assert run(notifier.notify("t", "b", "default", rule="r")) == ""
    assert not route.called
    assert ws.sent[0]["suppressed"] is True and ws.sent[0]["mode"] == "no-molestar"


@respx.mock
def test_priority_at_or_above_the_minimum_is_pushed():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "m1"}))
    notifier, ws = _policied(lambda now: DND)
    assert run(notifier.notify("t", "b", "high")) == "m1"
    assert route.called and ws.sent[0]["suppressed"] is False and "mode" not in ws.sent[0]


@respx.mock
def test_bypass_mode_and_alert_are_pushed_in_a_mode():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "m1"}))
    policy = ModePolicy("x", "max")
    notifier, ws = _policied(lambda now: policy)
    assert run(notifier.notify("t", "b", "min", bypass_mode=True)) == "m1"
    run(notifier.alert("a", "b"))
    assert route.call_count == 2 and all(m["suppressed"] is False for m in ws.sent)


@respx.mock
def test_no_policy_and_no_mode_push_everything():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "m1"}))
    notifier, _ = _policied(lambda now: None)
    run(notifier.notify("t", "b", "min"))
    notifier, _ = _policied(None)
    run(notifier.notify("t", "b", "min"))
    assert route.call_count == 2


@respx.mock
def test_a_raising_policy_means_no_policy(caplog):
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "m1"}))

    def boom(now):
        raise RuntimeError("bug")

    notifier, ws = _policied(boom)
    with caplog.at_level(logging.ERROR, logger="app.notifier"):
        assert run(notifier.notify("t", "b", "min")) == "m1"
    assert route.called and ws.sent[0]["suppressed"] is False
    assert "mode policy" in caplog.text


@respx.mock
def test_record_notifications_collects_every_call():
    respx.post(URL).mock(return_value=httpx.Response(200, json={"id": "m1"}))
    notifier, _ = _policied(lambda now: DND)

    async def go():
        with record_notifications() as records:
            await notifier.notify("uno", "b", "default")
            await notifier.notify("dos", "b", "max")
        await notifier.notify("fuera", "b", "default")
        return records

    assert run(go()) == [
        NotifyRecord("uno", "default", True, "no-molestar"),
        NotifyRecord("dos", "max", False, None),
    ]


@respx.mock
def test_records_are_kept_even_when_ntfy_fails():
    respx.post(URL).mock(return_value=httpx.Response(500))
    notifier, _ = _policied(None)

    async def go():
        with record_notifications() as records:
            with pytest.raises(NotifyError):
                await notifier.notify("t", "b")
        return records

    assert run(go()) == [NotifyRecord("t", "default", False, None)]


def test_notifier_exposes_its_clock():
    clock = FakeClock()
    assert Notifier(None, None, clock).clock is clock  # type: ignore[arg-type]
