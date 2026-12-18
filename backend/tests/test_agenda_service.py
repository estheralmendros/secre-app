"""CalendarService (specs/calendar/prd2.md section 5): respx + FakeClock + real pool."""

import asyncio
import contextlib
import dataclasses
import datetime as dt
import json
import logging
import urllib.parse

import httpx
import pytest
import respx

from app import db
from app.agenda.config import load_calendar_config
from app.agenda.service import CalendarService
from app.notifier import Notifier, NtfyClient, WsHub
from app.rules.loader import RuleSet
from tests.agenda_fixtures import (
    ACCESS_TOKEN,
    CLIENT_ID,
    CLIENT_SECRET,
    REFRESH_TOKEN,
    google_item,
    respx_google,
    write_config,
)
from tests.conftest import FakeClock

NTFY = "http://ntfy.test"
SECRETS = (CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN, ACCESS_TOKEN)


@contextlib.asynccontextmanager
async def _slot():
    yield


class Env:
    def __init__(self, tmp_path, clock, router, touch=None, **cfg):
        self.path = tmp_path / "assistant.db"
        c = db.connect(self.path)
        db.migrate(c)
        c.close()
        self.pool = db.ConnectionPool(self.path, size=2)
        self.clock = clock
        self.config = load_calendar_config(write_config(tmp_path / "calendar.yml", **cfg))
        self.router = router
        self.token, self.events = respx_google(router)
        self.behavior: dict[str, object] = {}  # calendar id -> int status | list of items
        self.requested: list[str] = []
        self.events.side_effect = self._answer
        self.ntfy = router.post(NTFY).respond(200, json={"id": "m1"})
        self.http = httpx.AsyncClient()
        self.notifier = Notifier(NtfyClient(NTFY, "", "t", self.http), WsHub(), clock)
        self.svc = CalendarService(
            self.config,
            pool=self.pool,
            db_slot=_slot,
            bus=None,
            notifier=self.notifier,
            clock=clock,
            http=self.http,
            **({} if touch is None else {"touch": touch}),
        )

    def _answer(self, request: httpx.Request) -> httpx.Response:
        cal = urllib.parse.unquote(request.url.path.split("/")[4])
        self.requested.append(cal)
        what = self.behavior.get(cal, [google_item(id=f"{cal}-1")])
        if isinstance(what, int):
            body = {"error": {"errors": [{"reason": "x"}]}}
            return httpx.Response(what, json=body)
        return httpx.Response(200, json={"items": what})

    def rows(self, sql="SELECT calendar_id, google_id FROM events ORDER BY 1, 2"):
        c = db.connect(self.path)
        try:
            return [tuple(r) for r in c.execute(sql).fetchall()]
        finally:
            c.close()

    def bodies(self):
        return [json.loads(c.request.content) for c in self.ntfy.calls]

    def close(self):
        self.pool.close()


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def router():
    with respx.mock(assert_all_called=False) as r:
        yield r


@pytest.fixture
def make_env(tmp_path, clock, router):
    envs = []

    def make(touch=None, **cfg):
        e = Env(tmp_path, clock, router, touch=touch, **cfg)
        envs.append(e)
        return e

    yield make
    for e in envs:
        e.close()


def run(coro):
    return asyncio.run(coro)


def test_sync_writes_rows_and_status(make_env, clock):
    e = make_env(calendar_ids=["primary", "work"])
    assert run(e.svc.sync()) is True
    assert e.rows() == [("primary", "primary-1"), ("work", "work-1")]
    st = e.svc.status()
    assert st.enabled and st.sync_minutes == 10
    assert st.last_sync_at == clock.now and st.last_success_at == clock.now
    assert st.last_error is None and st.error_kind is None and st.consecutive_failures == 0
    assert [(c.calendar_id, c.event_count, c.last_error) for c in st.calendars] == [
        ("primary", 1, None),
        ("work", 1, None),
    ]


def test_sync_touches_the_calendar_topic_when_rows_changed(make_env):
    touches = []
    e = make_env(touch=lambda *topics: touches.append(topics))
    assert run(e.svc.sync()) is True
    assert touches == [("calendar",)]
    assert run(e.svc.sync()) is True  # identical content: no second hint
    assert touches == [("calendar",)]


def test_declined_items_are_not_stored(make_env):
    e = make_env()
    e.behavior["primary"] = [google_item(id="a"), google_item(id="b", status="cancelled")]
    run(e.svc.sync())
    assert e.rows() == [("primary", "a")]


def test_start_triggers_one_sync_without_waiting(make_env):
    e = make_env()
    gate_seen = []

    async def go():
        gate = asyncio.Event()
        orig = e.events.side_effect

        async def slow(request):
            gate_seen.append(1)
            await gate.wait()
            return orig(request)

        e.events.side_effect = slow
        await e.svc.start()  # returns before the slow route answers
        assert e.rows() == []
        await asyncio.sleep(0.05)
        assert gate_seen == [1]
        gate.set()
        await e.svc._first_sync
        assert e.rows() == [("primary", "primary-1")]
        assert e.svc.status().calendars[0].event_count == 1
        await e.svc.stop()

    run(go())


def test_start_loads_persisted_state(make_env, clock):
    e = make_env(calendar_ids=["primary", "work"])
    run(e.svc.sync())
    first = clock.now
    clock.advance(hours=1)
    svc = CalendarService(
        e.config, pool=e.pool, db_slot=_slot, bus=None, notifier=e.notifier, clock=clock, http=e.http
    )

    async def go():
        e.events.side_effect = lambda r: httpx.Response(503)
        await svc.start()
        st = svc.status()
        assert st.last_success_at == first
        assert [(c.calendar_id, c.event_count, c.last_success_at) for c in st.calendars] == [
            ("primary", 1, first),
            ("work", 1, first),
        ]
        await svc.stop()

    run(go())


def test_start_partial_state_has_no_overall_success(make_env, clock):
    e = make_env(calendar_ids=["primary"])
    run(e.svc.sync())
    cfg = dataclasses.replace(e.config, calendar_ids=("primary", "other"))
    svc = CalendarService(
        cfg, pool=e.pool, db_slot=_slot, bus=None, notifier=e.notifier, clock=clock, http=e.http
    )

    async def go():
        e.events.side_effect = lambda r: httpx.Response(503)
        await svc.start()
        assert svc.status().last_success_at is None
        await svc.stop()

    run(go())


def test_sync_due_boundaries(make_env, clock):
    e = make_env()
    assert e.svc.sync_due(clock.now) is True  # no attempt yet
    run(e.svc.sync())
    assert e.svc.sync_due(clock.now + dt.timedelta(minutes=9, seconds=59)) is False
    assert e.svc.sync_due(clock.now + dt.timedelta(minutes=10)) is True


def test_sync_due_counts_failed_attempts(make_env, clock):
    e = make_env()
    e.behavior["primary"] = 503
    run(e.svc.sync())
    assert e.svc.sync_due(clock.now + dt.timedelta(minutes=9)) is False
    assert e.svc.sync_due(clock.now + dt.timedelta(minutes=10)) is True


def test_concurrent_sync_returns_false_and_no_sync_due(make_env, clock):
    e = make_env()

    async def go():
        gate = asyncio.Event()
        orig = e.events.side_effect

        async def slow(request):
            await gate.wait()
            return orig(request)

        e.events.side_effect = slow
        first = asyncio.create_task(e.svc.sync())
        await asyncio.sleep(0.05)
        calls = e.events.call_count
        assert e.svc.sync_due(clock.now + dt.timedelta(days=1)) is False
        assert await e.svc.sync() is False
        assert e.events.call_count == calls
        gate.set()
        assert await first is True

    run(go())


def fail_n(e, n, clock):
    for _ in range(n):
        run(e.svc.sync())
        clock.advance(minutes=10)


def test_alert_once_per_streak_and_recovery(make_env, clock):
    e = make_env()
    e.behavior["primary"] = 503
    fail_n(e, 1, clock)
    assert e.bodies() == []
    fail_n(e, 1, clock)
    (alert,) = e.bodies()
    assert alert["title"] == "Calendario: error de sincronización"
    assert alert["priority"] == 4
    assert alert["message"] == (
        "Han fallado 2 sincronizaciones seguidas con Google Calendar. "
        "Último error: http 503 on events.list (primary). Se reintentará cada 10 min."
    )
    fail_n(e, 1, clock)
    assert len(e.bodies()) == 1
    assert e.svc.status().consecutive_failures == 3
    del e.behavior["primary"]
    fail_n(e, 1, clock)
    ok = e.bodies()[1]
    assert (ok["title"], ok["priority"], ok["tags"]) == (
        "Calendario: sincronización restablecida",
        2,
        ["white_check_mark"],
    )
    assert ok["message"] == "La sincronización con Google Calendar vuelve a funcionar."
    assert e.svc.status().consecutive_failures == 0
    # a new streak alerts again on its second failure
    e.behavior["primary"] = 503
    fail_n(e, 2, clock)
    assert len(e.bodies()) == 3


def test_one_failure_then_success_is_silent(make_env, clock):
    e = make_env()
    e.behavior["primary"] = 503
    fail_n(e, 1, clock)
    del e.behavior["primary"]
    fail_n(e, 1, clock)
    assert e.bodies() == []


def test_recovery_notice_failure_is_swallowed(make_env, clock):
    e = make_env()
    e.behavior["primary"] = 503
    fail_n(e, 2, clock)
    e.ntfy.respond(500)
    del e.behavior["primary"]
    assert run(e.svc.sync()) is True
    assert e.svc.status().consecutive_failures == 0


def test_auth_error_alert_and_skips_remaining(make_env, clock):
    e = make_env(calendar_ids=["primary", "work"])
    e.token.respond(400, json={"error": "invalid_grant"})
    fail_n(e, 2, clock)
    assert e.requested == []
    st = e.svc.status()
    assert st.error_kind == "auth"
    assert [c.last_error for c in st.calendars] == [st.last_error, st.last_error]
    alert = e.bodies()[0]
    assert alert["title"] == "Calendario: acceso denegado"
    assert alert["message"] == (
        "Google ha rechazado el acceso al calendario (token caducado o revocado). En el PC ejecuta "
        "«python -m app.cli calendar-auth --client-secret <archivo>.json», pega el bloque en "
        "/etc/assistant/calendar.yml y reinicia el servicio."
    )
    assert alert["priority"] == 4


def test_failure_on_second_calendar_keeps_first(make_env, clock):
    e = make_env(calendar_ids=["primary", "work"])
    e.behavior["work"] = 404
    assert run(e.svc.sync()) is False
    assert e.rows() == [("primary", "primary-1")]
    st = e.svc.status()
    assert st.last_success_at is None and st.error_kind == "api" and st.consecutive_failures == 1
    assert st.calendars[0].last_error is None and st.calendars[0].event_count == 1
    assert "work" in st.calendars[1].last_error


def test_failure_keeps_old_rows_and_counts(make_env, clock):
    e = make_env()
    run(e.svc.sync())
    clock.advance(minutes=10)
    e.behavior["primary"] = 503
    run(e.svc.sync())
    assert e.rows() == [("primary", "primary-1")]
    entry = e.svc.status().calendars[0]
    assert entry.event_count == 1 and entry.last_error is not None and entry.last_success_at is not None


def test_unexpected_exception_is_recorded_as_api(make_env, caplog):
    e = make_env()
    e.events.side_effect = RuntimeError("boom " + SECRETS[0])
    with caplog.at_level(logging.INFO):
        assert run(e.svc.sync()) is False
    st = e.svc.status()
    assert st.error_kind == "api" and st.last_error == "unexpected: RuntimeError"


def test_logs_and_secrets(make_env, clock, caplog):
    e = make_env(calendar_ids=["primary", "work"])
    e.behavior["work"] = 503
    with caplog.at_level(logging.DEBUG):
        fail_n(e, 2, clock)
        del e.behavior["work"]
        run(e.svc.sync())
    text = caplog.text
    assert "calendar sync failed calendar=work kind=transient error=http 503" in text
    assert "calendar sync ok calendars=2 events=2" in text
    blob = text + json.dumps(e.bodies()) + repr(e.svc.status()) + repr(e.svc)
    for s in SECRETS:
        assert s not in blob


def test_disabled_service(clock, tmp_path, router):
    http = httpx.AsyncClient()
    svc = CalendarService(None, pool=None, db_slot=_slot, bus=None, notifier=None, clock=clock, http=http)
    st = svc.status()
    assert svc.enabled is False and st.enabled is False and st.sync_minutes is None
    assert svc.sync_due(clock.now) is False

    async def go():
        await svc.start()
        assert await svc.sync() is False
        await svc.tick(clock.now)
        await svc.stop()

    run(go())
    assert router.calls.call_count == 0


def test_tick_syncs_only_when_due(make_env, clock):
    e = make_env()
    run(e.svc.tick(clock.now))
    assert e.events.call_count == 1
    run(e.svc.tick(clock.now + dt.timedelta(minutes=5)))
    assert e.events.call_count == 1
    run(e.svc.tick(clock.now + dt.timedelta(minutes=10)))
    assert e.events.call_count == 2


def _rule(enabled, name, minutes):
    return type(
        "R",
        (),
        {"enabled": enabled, "when": type("W", (), {"name": name, "params": {"minutes_before": minutes}})()},
    )()


def test_on_ruleset_collects_lead_minutes(make_env):
    e = make_env()
    assert e.svc.lead_minutes == frozenset()
    rs = RuleSet(
        rules=(
            _rule(True, "calendar.event_starting", 10),
            _rule(True, "calendar.event_starting", 30),
            _rule(False, "calendar.event_starting", 60),
            _rule(True, "email.received", 5),
        )
    )
    run(e.svc.on_ruleset(rs))
    assert e.svc.lead_minutes == frozenset({10, 30})
