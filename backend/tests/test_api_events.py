import datetime as dt
import json
import threading

import pytest

from app.bus import BusFull, Event


@pytest.fixture
def received(app):
    """Events the real bus consumer hands to a subscribed handler."""

    class Received(list):
        got = threading.Event()

        def wait(self) -> bool:
            return self.got.wait(5)

    events = Received()

    async def handler(ev: Event) -> None:
        events.append(ev)
        events.got.set()

    app.state.bus.subscribe(handler)
    return events


def test_post_event_is_accepted_and_published_with_the_token_device(paired_client, received):
    r = paired_client.post(
        "/api/v1/events",
        json={"type": "context.wifi_connected", "ts": "2026-12-09T08:42:10+01:00", "data": {"ssid": "Casa"}},
    )
    assert r.status_code == 202
    assert r.json() == {
        "event": {
            "type": "context.wifi_connected",
            "ts": "2026-12-09T07:42:10Z",
            "device_id": paired_client.device["id"],
            "data": {"ssid": "Casa"},
        }
    }
    assert received.wait()
    assert received[0].device_id == paired_client.device["id"]
    assert received[0].ts == dt.datetime(2026, 12, 9, 7, 42, 10, tzinfo=dt.UTC)


def test_ts_and_data_default(paired_client):
    r = paired_client.post("/api/v1/events", json={"type": "foo.bar"})
    assert r.status_code == 202
    ev = r.json()["event"]
    assert ev["ts"] == "2026-12-09T07:00:00Z"  # the injected clock
    assert ev["data"] == {}


def nested(depth: int):
    value: object = 1
    for _ in range(depth - 1):
        value = {"k": value}
    return value


@pytest.mark.parametrize(
    "body",
    [
        {"type": "schedule"},
        {"type": "Bad Type"},
        {"type": "a." + "b" * 70},
        {},
        {"type": "foo.bar", "ts": "2026-12-09T08:42:10"},  # no offset
        {"type": "foo.bar", "ts": "yesterday"},
        {"type": "foo.bar", "data": [1, 2]},
        {"type": "foo.bar", "data": {"blob": "x" * 20_000}},
        {"type": "foo.bar", "data": nested(9)},
        {"type": "foo.bar", "device_id": 99},
        {"type": "foo.bar", "extra": 1},
    ],
)
def test_invalid_bodies_are_422(paired_client, body):
    r = paired_client.post("/api/v1/events", json=body)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_depth_8_and_16kb_are_the_limits(paired_client):
    assert (
        paired_client.post("/api/v1/events", json={"type": "foo.bar", "data": nested(8)}).status_code == 202
    )
    ok = {"s": "x" * (16 * 1024 - len(json.dumps({"s": ""}, separators=(",", ":"))))}
    assert paired_client.post("/api/v1/events", json={"type": "foo.bar", "data": ok}).status_code == 202
    ok["s"] += "x"
    assert paired_client.post("/api/v1/events", json={"type": "foo.bar", "data": ok}).status_code == 422


def test_bus_full_is_503(paired_client, app, monkeypatch):
    def boom(event):
        raise BusFull("full")

    monkeypatch.setattr(app.state.bus, "publish", boom)
    r = paired_client.post("/api/v1/events", json={"type": "foo.bar"})
    assert r.status_code == 503
    err = r.json()["error"]
    assert err["code"] == "BUS_FULL"
    assert err["message"] == "El asistente está ocupado; inténtalo de nuevo."


# --- reserved event types (specs/email-triage/prd.md "Forged email events are refused") ---------------


@pytest.mark.parametrize("type_", ["email.received", "email.anything", "email.x.y"])
def test_email_events_cannot_be_forged(paired_client, monkeypatch, type_):
    published = []
    monkeypatch.setattr(paired_client.app.state.bus, "publish_threadsafe", published.append)
    r = paired_client.post("/api/v1/events", json={"type": type_, "data": {"level": "vip"}})
    assert r.status_code == 422
    assert r.json() == {
        "error": {
            "code": "EVENT_TYPE_RESERVED",
            "message": "Los eventos «email.*» solo los genera el asistente.",
            "details": {"fields": {"type": "reservado"}},
        }
    }
    assert published == []


@pytest.mark.parametrize("type_", ["emails.foo", "context.email", "emailx.y"])
def test_similar_event_types_are_still_accepted(paired_client, type_):
    assert paired_client.post("/api/v1/events", json={"type": type_}).status_code == 202


def test_reserved_prefixes_constant():
    from app.api.events import RESERVED_EVENT_PREFIXES

    assert RESERVED_EVENT_PREFIXES == ("email.", "calendar.")


@pytest.mark.parametrize("type_", ["calendar.event_starting", "calendar.x"])
def test_calendar_events_cannot_be_forged(paired_client, monkeypatch, type_):
    published = []
    monkeypatch.setattr(paired_client.app.state.bus, "publish_threadsafe", published.append)
    r = paired_client.post("/api/v1/events", json={"type": type_})
    assert r.status_code == 422
    assert r.json() == {
        "error": {
            "code": "EVENT_TYPE_RESERVED",
            "message": "Los eventos «calendar.*» solo los genera el asistente.",
            "details": {"fields": {"type": "reservado"}},
        }
    }
    assert published == []


@pytest.mark.parametrize("type_", ["calendars.x", "context.calendar", "alarm.dismissed"])
def test_calendar_lookalike_event_types_are_still_accepted(paired_client, type_):
    assert paired_client.post("/api/v1/events", json={"type": type_}).status_code == 202


def test_reserved_event_types_constant():
    from app.api.events import RESERVED_EVENT_TYPES

    assert RESERVED_EVENT_TYPES == ("context.changed",)


def test_context_changed_cannot_be_forged(paired_client, monkeypatch):
    published = []
    monkeypatch.setattr(paired_client.app.state.bus, "publish_threadsafe", published.append)
    r = paired_client.post("/api/v1/events", json={"type": "context.changed", "data": {"key": "mode"}})
    assert r.status_code == 422
    assert r.json() == {
        "error": {
            "code": "EVENT_TYPE_RESERVED",
            "message": "El evento «context.changed» solo lo genera el asistente.",
            "details": {"fields": {"type": "reservado"}},
        }
    }
    assert published == []


@pytest.mark.parametrize("type_", ["context.changed_x", "context.wifi_connected", "context.change"])
def test_other_context_events_are_accepted(paired_client, type_):
    assert paired_client.post("/api/v1/events", json={"type": type_}).status_code == 202
