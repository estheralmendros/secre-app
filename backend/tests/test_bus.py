import asyncio
import datetime as dt
import logging

import anyio
import pytest
from fastapi.testclient import TestClient

from app.bus import EVENT_TYPE_RE, BusFull, Event, EventBus, is_valid_event_type

TS = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)


def ev(type_: str = "a.b", **data) -> Event:
    return Event(type=type_, ts=TS, device_id=None, data=data)


def test_event_to_json():
    e = Event(
        "context.wifi_connected",
        dt.datetime(2026, 12, 9, 8, 42, 10, tzinfo=dt.timezone(dt.timedelta(hours=1))),
        3,
        {"ssid": "Casa"},
    )
    assert e.to_json() == {
        "type": "context.wifi_connected",
        "ts": "2026-12-09T07:42:10Z",
        "device_id": 3,
        "data": {"ssid": "Casa"},
    }
    assert type(e.to_json()["data"]) is dict


def test_event_is_frozen_and_requires_an_aware_ts():
    with pytest.raises(AttributeError):
        ev().type = "x.y"  # type: ignore[misc]
    with pytest.raises(ValueError):
        Event("a.b", dt.datetime(2026, 12, 9), None, {})


@pytest.mark.parametrize("t", ["foo.bar", "context.wifi_connected", "a1.b2.c3", "email.label"])
def test_valid_event_types(t):
    assert EVENT_TYPE_RE.match(t) and is_valid_event_type(t)


@pytest.mark.parametrize(
    "t", ["schedule", "Bad Type", "foo.", ".foo", "Foo.bar", "1a.b", "a..b", "a.b\n", ""]
)
def test_invalid_event_types(t):
    assert not is_valid_event_type(t)


def test_type_of_64_chars_is_the_maximum():
    assert is_valid_event_type("a." + "b" * 62)  # 64
    assert not is_valid_event_type("a." + "b" * 63)  # 65


def test_events_are_handled_in_order_and_a_failing_handler_does_not_stop_the_consumer(caplog):
    seen: list[str] = []

    async def handler(event: Event) -> None:
        if event.type == "first.event":
            raise RuntimeError("boom")
        seen.append(event.type)

    async def main():
        bus = EventBus()
        bus.subscribe(handler)
        bus.publish(ev("first.event"))
        bus.publish(ev("second.event"))
        bus.publish(ev("third.event"))
        task = asyncio.create_task(bus.run())
        await bus._queue.join()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with caplog.at_level(logging.ERROR, logger="app.bus"):
        asyncio.run(main())
    assert seen == ["second.event", "third.event"]
    assert any("first.event" in r.getMessage() for r in caplog.records)


def test_without_a_subscriber_events_are_only_logged(caplog):
    async def main():
        bus = EventBus()
        bus.publish(ev("a.b"))
        task = asyncio.create_task(bus.run())
        await bus._queue.join()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with caplog.at_level(logging.INFO, logger="app.bus"):
        asyncio.run(main())
    assert any("a.b" in r.getMessage() for r in caplog.records)


def test_only_one_consumer_may_subscribe():
    bus = EventBus()

    async def h(event: Event) -> None: ...

    bus.subscribe(h)
    with pytest.raises(RuntimeError):
        bus.subscribe(h)


def test_publish_to_a_full_queue_raises_bus_full():
    bus = EventBus(maxsize=2)
    bus.publish(ev())
    bus.publish(ev())
    with pytest.raises(BusFull):
        bus.publish(ev())


def test_publish_threadsafe_from_a_worker_thread_delivers_and_raises_bus_full_in_the_thread():
    seen: list[str] = []

    async def handler(event: Event) -> None:
        seen.append(event.type)

    async def main():
        bus = EventBus(maxsize=1)
        bus.subscribe(handler)
        await anyio.to_thread.run_sync(bus.publish_threadsafe, ev("a.one"))
        with pytest.raises(BusFull):  # raised in the worker thread, propagated to the caller
            await anyio.to_thread.run_sync(bus.publish_threadsafe, ev("a.two"))
        task = asyncio.create_task(bus.run())
        await bus._queue.join()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    anyio.run(main)
    assert seen == ["a.one"]


def test_publish_threadsafe_outside_an_anyio_thread_raises_runtime_error():
    with pytest.raises(RuntimeError):
        EventBus().publish_threadsafe(ev())


def test_the_bus_survives_a_second_event_loop_and_keeps_queued_events():
    """A second lifespan (e.g. a second TestClient) runs the same bus on a new event loop."""
    seen: list[str] = []

    async def handler(event: Event) -> None:
        seen.append(event.type)

    bus = EventBus()
    bus.subscribe(handler)

    async def cycle(*types: str):
        for t in types:
            bus.publish(ev(t))
        task = asyncio.create_task(bus.run())
        await asyncio.sleep(0.05)  # let the consumer block on an empty queue (binds the loop)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cycle("a.one"))
    bus.publish(ev("a.queued_between"))
    asyncio.run(cycle("a.two"))
    assert seen == ["a.one", "a.queued_between", "a.two"]


# --- make_event_handler (specs/phone-signals/prd2.md section 1.4) -------------------------------------

CASA_RULE = """\
id: en-casa
when: email.received
if: {context: {network: casa}}
then:
  - test.record: {n: "{{ context.network }}"}
"""
WIFI_RULE = """\
id: wifi
when: context.wifi_connected
if: {context: {network: casa}}
then:
  - test.record: {}
"""


def _handler_app(settings, clock, files):
    from tests.rules_runtime import build_app

    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    (settings.rules_dir / "context.yml").write_text(
        "networks:\n  - {ssid: MiCasa, name: casa}\nmodes:\n  casa: {}\n", encoding="utf-8"
    )
    app = build_app(settings, clock, files)
    app.state.context_file.reload()
    return app


def _run_handler(app, *events):
    from app.rules.wiring import make_event_handler

    handler = make_event_handler(app)

    async def go():
        for e in events:
            await handler(e)

    asyncio.run(go())


def test_context_event_updates_state_before_rules_are_evaluated(settings, clock, conn):
    from tests.rules_runtime import runs

    app = _handler_app(settings, clock, {"wifi": WIFI_RULE})
    _run_handler(app, ev("context.wifi_connected", ssid="MiCasa"))
    assert [r["status"] for r in runs(conn)] == ["ok"]  # the rule saw network=casa
    assert app.state.services["context"].snapshot(clock()).network.value == "casa"


def test_context_changed_is_published_behind_the_current_event(settings, clock):
    app = _handler_app(settings, clock, {})
    _run_handler(app, ev("context.wifi_connected", ssid="MiCasa"))
    assert app.state.bus._queue.qsize() == 1
    queued = app.state.bus._queue.get_nowait()
    assert queued.type == "context.changed"
    assert queued.data["key"] == "network" and queued.data["new"] == "casa"
    assert queued.data["source"] == "auto"


def test_context_changed_events_do_not_touch_the_state(settings, clock, monkeypatch):
    app = _handler_app(settings, clock, {})
    svc = app.state.services["context"]

    async def boom(*a, **k):
        raise AssertionError("apply_event must not run for context.changed")

    monkeypatch.setattr(svc, "apply_event", boom)
    _run_handler(app, ev("context.changed", key="mode", old=None, new="casa", source="auto", origin="x"))


def test_failing_context_handler_still_lets_rules_run(settings, clock, conn, monkeypatch, caplog):
    from tests.rules_runtime import runs

    app = _handler_app(
        settings, clock, {"r": "id: r\nwhen: context.wifi_connected\nthen:\n  - test.record: {}\n"}
    )

    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(app.state.services["context"], "apply_event", boom)
    with caplog.at_level(logging.ERROR):
        _run_handler(app, ev("context.wifi_connected", ssid="MiCasa"))
    assert [r["status"] for r in runs(conn)] == ["ok"]
    assert any("context" in r.getMessage() for r in caplog.records)


def test_voice_command_is_dispatched_and_rules_still_run(settings, clock, conn):
    from tests.rules_runtime import runs

    app = _handler_app(settings, clock, {"v": "id: v\nwhen: voice.command\nthen:\n  - test.record: {}\n"})
    _run_handler(app, ev("voice.command", text="hola"))
    assert [(r["rule"], r["status"]) for r in runs(conn)] == [("voice:", "no_match"), ("v", "ok")]


def test_lifespan_installs_the_handler_as_default(app):
    with TestClient(app):
        assert app.state.bus._default is not None
        assert app.state.bus._default != app.state.runner.handle_event
