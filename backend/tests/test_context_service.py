"""ContextService: cache, write-through, context.changed (specs/phone-signals/prd.md section 4.4)."""

import asyncio
import contextlib
import datetime as dt
import logging
import sqlite3
import threading
from types import MappingProxyType, SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import db
from app.bus import BusFull, Event
from app.context import store
from app.context.config import parse_context_config
from app.context.service import ContextService
from app.context.state import ContextChange, ContextError, Write, plan_auto_mode, plan_event
from app.main import create_app
from tests.conftest import DEFAULT_NOW, LOGIN, FakeClock

NOW = DEFAULT_NOW
H = dt.timedelta(hours=1)

CONFIG = parse_context_config(
    """
networks:
  - {ssid: MiCasa_5G, name: casa, location: casa}
places: [casa, oficina]
modes:
  casa: {}
  no-molestar: {min_priority: high}
override_max_hours: 4
"""
)


class FakeBus:
    def __init__(self):
        self.events: list[Event] = []
        self.full = False

    def publish(self, event):
        if self.full:
            raise BusFull("full")
        self.events.append(event)

    publish_threadsafe = publish


@contextlib.asynccontextmanager
async def slot():
    yield


@pytest.fixture
def pool(tmp_path):
    path = tmp_path / "ctx.db"
    c = db.connect(path)
    db.migrate(c)
    c.close()
    p = db.ConnectionPool(path, size=2)
    yield p
    p.close()


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def bus():
    return FakeBus()


@pytest.fixture
def svc(pool, bus, clock):
    s = ContextService(lambda: pool, SimpleNamespace(current=CONFIG), bus, clock)
    with pool.connection() as conn:
        s.load(conn)
    return s


def wifi(ssid="MiCasa_5G", device=5):
    return Event("context.wifi_connected", NOW, device, {"ssid": ssid})


def db_rows(pool):
    with pool.connection() as conn:
        return store.load_rows(conn)


def apply_event_sync(svc, pool, event, now=NOW):
    with pool.connection() as conn:
        return svc.apply_sync(
            conn,
            lambda rows: plan_event(event, rows, CONFIG, now),
            now,
            device_id=event.device_id,
            origin=f"event:{event.type}",
            source="auto",
        )


# --- store ---------------------------------------------------------------------------------------


def test_store_upsert_replaces_and_delete(pool):
    from app.context.state import StateRow

    with pool.connection() as conn:
        store.upsert_row(conn, StateRow("location", "casa", NOW, NOW + H, 1, "api"))
        store.upsert_row(conn, StateRow("location", None, NOW + H, None, None, "event:x"))
        rows = store.load_rows(conn)
        assert rows["location"] == StateRow("location", None, NOW + H, None, None, "event:x")
        store.delete_row(conn, "location")
        store.delete_row(conn, "location")  # idempotent
        assert store.load_rows(conn) == {}


# --- apply_sync ----------------------------------------------------------------------------------


def test_empty_snapshot(svc):
    assert svc.snapshot(NOW).as_vars() == {"mode": None, "location": None, "network": None}
    assert svc.policy(NOW) is None


def test_apply_sync_writes_refreshes_cache_and_returns_changes(svc, pool):
    changes = apply_event_sync(svc, pool, wifi())
    assert changes == [ContextChange("location", None, "casa"), ContextChange("network", None, "casa")]
    assert svc.snapshot(NOW).as_vars() == {"mode": None, "location": "casa", "network": "casa"}
    stored = db_rows(pool)
    assert stored["network"].device_id == 5 and stored["network"].origin == "event:context.wifi_connected"
    assert stored["network"].set_at == NOW and stored["network"].expires_at == NOW + 12 * H
    assert isinstance(svc._rows, MappingProxyType)


def test_apply_sync_noop_returns_no_changes(svc, pool):
    apply_event_sync(svc, pool, wifi())
    assert apply_event_sync(svc, pool, wifi()) == []


def test_apply_sync_delete_write(svc, pool):
    with pool.connection() as conn:
        svc.apply_sync(
            conn,
            lambda r: [Write("mode_auto", "casa", None)],
            NOW,
            device_id=None,
            origin="api",
            source="auto",
        )
        svc.apply_sync(
            conn,
            lambda r: [Write("mode_auto", None, None, delete=True)],
            NOW,
            device_id=None,
            origin="api",
            source="auto",
        )
    assert "mode_auto" not in db_rows(pool)
    assert svc.snapshot(NOW).mode.value is None


def test_plan_sees_committed_rows(svc, pool):
    seen = []
    apply_event_sync(svc, pool, wifi())
    with pool.connection() as conn:
        svc.apply_sync(
            conn, lambda rows: seen.append(set(rows)) or [], NOW, device_id=None, origin="api", source="auto"
        )
    assert seen == [{"location", "network"}]


def test_context_error_leaves_cache_and_table_unchanged(svc, pool):
    apply_event_sync(svc, pool, wifi())
    before = svc._rows
    with pool.connection() as conn, pytest.raises(ContextError):
        svc.apply_sync(
            conn,
            lambda rows: plan_auto_mode("nope", CONFIG),
            NOW,
            device_id=None,
            origin="api",
            source="auto",
        )
    assert svc._rows is before
    assert set(db_rows(pool)) == {"location", "network"}


def test_failed_transaction_keeps_old_mapping(svc, pool):
    before = svc.snapshot(NOW)
    with pool.connection() as conn, pytest.raises(sqlite3.IntegrityError):
        svc.apply_sync(
            conn, lambda rows: [Write("bogus", "x", None)], NOW, device_id=None, origin="api", source="auto"
        )
    assert svc.snapshot(NOW) == before and db_rows(pool) == {}


def test_snapshot_does_not_wait_for_the_writer_lock(svc):
    result = []
    with svc._write_lock:  # a writer is "busy"
        t = threading.Thread(target=lambda: result.append((svc.snapshot(NOW), svc.policy(NOW))))
        t.start()
        t.join(timeout=2)
        assert not t.is_alive()
    assert result[0][1] is None


def test_policy_of_effective_mode(svc, pool):
    with pool.connection() as conn:
        svc.apply_sync(
            conn,
            lambda r: [Write("mode_auto", "no-molestar", None)],
            NOW,
            device_id=None,
            origin="api",
            source="auto",
        )
    p = svc.policy(NOW)
    assert (p.mode, p.min_priority) == ("no-molestar", "high")


def test_unknown_mode_warns_once_per_config_load(svc, pool, caplog):
    with pool.connection() as conn:
        svc.apply_sync(
            conn,
            lambda r: [Write("mode_auto", "viejo", None)],
            NOW,
            device_id=None,
            origin="api",
            source="auto",
        )
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            assert svc.policy(NOW).min_priority == "min"
    assert sum("viejo" in r.getMessage() for r in caplog.records) == 1
    caplog.clear()
    svc._config.current = parse_context_config("modes: {casa: {}}")  # a new config load
    with caplog.at_level(logging.WARNING):
        svc.snapshot(NOW)
        svc.snapshot(NOW)
    assert sum("viejo" in r.getMessage() for r in caplog.records) == 1


# --- load ----------------------------------------------------------------------------------------


def test_load_after_restart_on_same_db(settings, clock):
    app1 = create_app(settings, clock=clock)
    s1 = app1.state.services["context"]
    with app1.state.pool.connection() as conn:
        s1.load(conn)
    apply_event_sync(s1, app1.state.pool, wifi())
    app1.state.pool.close()

    app2 = create_app(settings, clock=clock)
    s2 = app2.state.services["context"]
    assert s2.snapshot(NOW).as_vars()["network"] is None  # before load()
    with app2.state.pool.connection() as conn:
        s2.load(conn)
    assert s2.snapshot(NOW).as_vars() == {"mode": None, "location": "casa", "network": "casa"}
    app2.state.pool.close()


# --- async helpers and context.changed ----------------------------------------------------------


def run(coro):
    return asyncio.run(coro)


def set_mode(svc, mode, **kw):
    kw.setdefault("manual", False)
    kw.setdefault("until", None)
    return run(svc.set_mode(mode, origin="api", device_id=2, db_slot=slot, **kw))


def test_set_mode_auto_publishes_context_changed_once(svc, bus):
    res = set_mode(svc, "casa")
    assert [c.key for c in res.changes] == ["mode"]
    assert res.snapshot.mode.value == "casa" and res.until is None and res.capped is False
    assert len(bus.events) == 1
    e = bus.events[0]
    assert (e.type, e.device_id) == ("context.changed", None)
    assert e.data == {"key": "mode", "old": None, "new": "casa", "source": "auto", "origin": "api"}
    set_mode(svc, "casa")  # no-op
    assert len(bus.events) == 1


def test_manual_override_and_auto_during_override(svc, bus):
    res = set_mode(svc, "no-molestar", manual=True, until=NOW + 10 * H)
    assert res.capped is True and res.until == NOW + 4 * H
    assert bus.events[-1].data["source"] == "manual"
    n = len(bus.events)
    set_mode(svc, "casa")  # recorded, no effective change
    assert len(bus.events) == n
    assert svc.snapshot(NOW).mode.value == "no-molestar"
    res = run(svc.clear_override(origin="api", device_id=None, db_slot=slot))
    assert [(c.old, c.new) for c in res.changes] == [("no-molestar", "casa")]
    assert bus.events[-1].data["source"] == "manual" and len(bus.events) == n + 1
    assert res.cleared is True
    res = run(svc.clear_override(origin="api", device_id=None, db_slot=slot))
    assert res.cleared is False
    assert res.changes == () and len(bus.events) == n + 1


def test_set_mode_unknown_raises_and_changes_nothing(svc, bus):
    with pytest.raises(ContextError):
        set_mode(svc, "x")
    assert bus.events == [] and svc.snapshot(NOW).mode.value is None


def test_apply_event_publishes_auto_events(svc, bus):
    changes = run(svc.apply_event(wifi(), slot))
    assert {c.key for c in changes} == {"location", "network"}
    assert sorted(e.data["key"] for e in bus.events) == ["location", "network"]
    assert all(
        e.data["source"] == "auto" and e.data["origin"] == "event:context.wifi_connected" for e in bus.events
    )
    assert run(svc.apply_event(Event("context.alarm_dismissed", NOW, 1, {}), slot)) == []


def test_bus_full_is_logged_and_state_stands(svc, bus, caplog):
    bus.full = True
    with caplog.at_level(logging.WARNING):
        set_mode(svc, "casa")
    assert svc.snapshot(NOW).mode.value == "casa"
    assert "context.changed" in caplog.text


# --- app wiring ----------------------------------------------------------------------------------


def test_registered_in_app_services(app):
    assert isinstance(app.state.services["context"], ContextService)


def test_lifespan_loads_rows_on_every_cycle_and_uses_current_pool(app, settings):
    svc = app.state.services["context"]
    c = db.connect(settings.db_path)
    c.execute(
        "INSERT INTO context_state (key, value, set_at, expires_at, origin) VALUES "
        "('mode_auto', 'casa', '2026-12-09T06:00:00Z', NULL, 'api')"
    )
    c.close()
    first_pool = app.state.pool
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
        assert svc.snapshot(NOW).mode.value == "casa"
    assert first_pool.closed
    c = db.connect(settings.db_path)
    c.execute("DELETE FROM context_state")
    c.close()
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
        assert app.state.pool is not first_pool
        assert svc.snapshot(NOW).mode.value is None  # reloaded
        run(svc.set_mode("casa", manual=False, until=None, origin="api", device_id=None, db_slot=slot))
        assert "mode_auto" in db_rows(app.state.pool)


def test_publish_changes_touches_the_context_topic_only_when_something_changed(pool, bus, clock):
    touches = []
    s = ContextService(
        lambda: pool, SimpleNamespace(current=CONFIG), bus, clock, touch=lambda *t: touches.append(t)
    )
    with pool.connection() as conn:
        s.load(conn)
    s.publish_changes([], "event", "x", threadsafe=False)
    assert touches == []
    changes = apply_event_sync(s, pool, wifi())
    s.publish_changes(changes, "event", "x", threadsafe=False)
    assert touches == [("context",)]
