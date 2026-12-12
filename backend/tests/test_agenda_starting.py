"""calendar.event_starting trigger and publisher (specs/calendar/prd3.md section 3)."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import logging

import pytest

from app import db
from app.agenda import starting
from app.agenda.related import EmailCandidate
from app.agenda.starting import UpcomingEvent, due_starts, event_data, publish_due
from app.bus import Event
from app.rules.model import RuleError, parse_rule
from tests.agenda_runtime import dispatch, insert_event, make_app
from tests.rules_helpers import registry_with_actions
from tests.rules_runtime import rule_text, runs

UTC = dt.UTC


def utc(h, m=0, d=14, mo=12, y=2026):
    return dt.datetime(y, mo, d, h, m, tzinfo=UTC)


def up(gid="g1", start=None, end=None, **over):
    start = start or utc(10)
    kw = dict(
        google_id=gid,
        calendar_id="primary",
        title="Revisión trimestral",
        location="Sala 2",
        start=start,
        end=end or start + dt.timedelta(hours=1),
        attendees=("ana@example.com", "luis@example.com"),
        organizer="ana@example.com",
        html_link="https://www.google.com/calendar/event?eid=N2txM2My",
    )
    kw.update(over)
    return UpcomingEvent(**kw)


# ---- pure ------------------------------------------------------------------------------------------


def test_due_starts_window_is_inclusive_of_lead_and_exclusive_of_start():
    e = up()
    assert due_starts([e], [10], utc(9, 49)) == []
    assert due_starts([e], [10], utc(9, 50)) == [(e, 10)]
    assert due_starts([e], [10], utc(10) - dt.timedelta(seconds=1)) == [(e, 10)]
    assert due_starts([e], [10], utc(10)) == []


def test_due_starts_orders_by_start_then_lead_and_skips_other_leads():
    a, b = up("a", utc(10, 30)), up("b", utc(10, 5))
    got = due_starts([a, b], [30, 10], utc(10, 0))
    assert got == [(b, 10), (b, 30), (a, 30)]
    assert due_starts([a], [10], utc(10, 0)) == []


def test_due_starts_empty_inputs():
    assert due_starts([], [10], utc(9)) == []
    assert due_starts([up()], [], utc(9, 55)) == []


def test_event_data_contract_winter():
    rel = [EmailCandidate(812, "Ana García", "ana@example.com", "Re: cifras", "2026-12-13T17:02:11Z")]
    assert event_data(up(), 10, rel) == {
        "event_id": "g1",
        "calendar_id": "primary",
        "title": "Revisión trimestral",
        "start": "2026-12-14T10:00:00Z",
        "end": "2026-12-14T11:00:00Z",
        "start_local": "11:00",
        "end_local": "12:00",
        "date_local": "2026-12-14",
        "location": "Sala 2",
        "attendees": ["ana@example.com", "luis@example.com"],
        "organizer": "ana@example.com",
        "html_link": "https://www.google.com/calendar/event?eid=N2txM2My",
        "minutes_before": 10,
        "related_emails": [
            {
                "email_id": 812,
                "from_name": "Ana García",
                "from_addr": "ana@example.com",
                "subject": "Re: cifras",
                "received_at": "2026-12-13T17:02:11Z",
            }
        ],
    }


def test_event_data_summer_time_and_local_date_after_midnight():
    # 2026-06-14 22:30Z = 00:30 on the 15th in Madrid (CEST, UTC+2)
    e = up(start=utc(22, 30, d=14, mo=6), end=utc(23, 30, d=14, mo=6), html_link=None, title="", location="")
    d = event_data(e, 30, [])
    assert (d["start_local"], d["end_local"], d["date_local"]) == ("00:30", "01:30", "2026-06-15")
    assert d["html_link"] is None and d["title"] == "" and d["location"] == "" and d["related_emails"] == []


def test_event_data_dst_change_day():
    # 2026-03-29: clocks go forward at 02:00 -> 03:00. 08:00Z is 10:00 CEST.
    e = up(start=utc(8, 0, d=29, mo=3), end=utc(9, 0, d=29, mo=3))
    d = event_data(e, 10, [])
    assert (d["start_local"], d["end_local"], d["date_local"]) == ("10:00", "11:00", "2026-03-29")
    # 2026-10-25: clocks go back at 03:00 -> 02:00. 23:30Z on the 24th is 01:30 CEST on the 25th.
    e = up(start=utc(23, 30, d=24, mo=10), end=utc(0, 30, d=25, mo=10))
    d = event_data(e, 10, [])
    assert (d["start_local"], d["date_local"]) == ("01:30", "2026-10-25")


# ---- trigger ---------------------------------------------------------------------------------------


RANGE_MSG = "minutes_before must be an integer from 1 to 120"


def parse(when):
    text = f"id: t\nwhen: {when}\nthen:\n  - test.record: {{x: 1}}\n"
    return parse_rule(text, "t.yml", registry_with_actions())


@pytest.mark.parametrize(
    "when",
    [
        "calendar.event_starting",
        "{calendar.event_starting: {}}",
        "{calendar.event_starting: {minutes_before: 10}}",
    ],
)
def test_three_yaml_forms_mean_ten_minutes(when):
    assert parse(when).when.params == {"minutes_before": 10}


@pytest.mark.parametrize(
    ("when", "message"),
    [
        ("{calendar.event_starting: {minutes_before: 0}}", RANGE_MSG),
        ("{calendar.event_starting: {minutes_before: 121}}", RANGE_MSG),
        ('{calendar.event_starting: {minutes_before: "10"}}', RANGE_MSG),
        ("{calendar.event_starting: {minutes_before: true}}", RANGE_MSG),
        ("{calendar.event_starting: {lead: 5}}", "unknown calendar.event_starting key 'lead'"),
    ],
)
def test_invalid_params(when, message):
    with pytest.raises(RuleError) as exc:
        parse(when)
    assert message in str(exc.value)


def test_boundaries_are_valid():
    assert parse("{calendar.event_starting: {minutes_before: 1}}").when.params["minutes_before"] == 1
    assert parse("{calendar.event_starting: {minutes_before: 120}}").when.params["minutes_before"] == 120


def test_matcher_checks_type_device_and_minutes():
    rule = parse("{calendar.event_starting: {minutes_before: 30}}")

    def ev(type_="calendar.event_starting", device=None, minutes=30):
        return Event(type=type_, ts=utc(9), device_id=device, data={"minutes_before": minutes})

    assert rule.when.matches(ev())
    assert not rule.when.matches(ev(minutes=10))
    assert not rule.when.matches(ev(device=3))
    assert not rule.when.matches(ev(type_="email.received"))


# ---- publisher through an app ----------------------------------------------------------------------

LOCAL_11 = utc(10)  # 11:00 Europe/Madrid in December


def build(settings, clock, tmp_path, rules=None, **cfg):
    files = rules if rules is not None else {"r10": rule_text("r10", when="calendar.event_starting")}
    return make_app(settings, clock, tmp_path, files, **cfg)


def tick(clock, service, h, m):
    clock.now = utc(h, m)
    return asyncio.run(publish_due(service, clock.now))


def test_ten_minutes_before_fires_once(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    insert_event(
        conn, "g1", LOCAL_11, attendees='["ana@example.com"]', organizer="ana@example.com", location="Sala 2"
    )
    assert tick(clock, svc, 9, 49) == 0 and svc._bus.events == []
    assert tick(clock, svc, 9, 50) == 1
    (published,) = svc._bus.events
    assert published.type == "calendar.event_starting" and published.device_id is None
    assert published.ts == utc(9, 50)
    assert published.data["start_local"] == "11:00" and published.data["minutes_before"] == 10
    assert published.data["event_id"] == "g1" and published.data["location"] == "Sala 2"
    assert set(published.data) == set(event_data(up(), 10, []))
    assert tick(clock, svc, 9, 51) == 0
    assert len(svc._bus.events) == 1


def test_restart_does_not_repeat(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    assert tick(clock, svc, 9, 50) == 1
    app2, svc2 = build(settings, clock, tmp_path)  # new app, same DB
    assert tick(clock, svc2, 9, 55) == 0
    assert svc2._bus.events == []


def test_two_lead_times_run_only_their_own_rule(settings, clock, tmp_path, conn):
    rules = {
        "r10": rule_text("r10", when="calendar.event_starting"),
        "r30": rule_text("r30", when="{calendar.event_starting: {minutes_before: 30}}"),
    }
    app, svc = build(settings, clock, tmp_path, rules)
    assert svc.lead_minutes == {10, 30}
    insert_event(conn, "g1", LOCAL_11)
    assert tick(clock, svc, 9, 30) == 1
    dispatch(app, svc)
    assert [r["rule"] for r in runs(conn)] == ["r30"]
    assert tick(clock, svc, 9, 50) == 1
    dispatch(app, svc)
    assert [r["rule"] for r in runs(conn)] == ["r30", "r10"]


def test_downtime_sends_nothing_late(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    assert tick(clock, svc, 9, 44) == 0  # last tick before the outage: nothing due yet
    assert tick(clock, svc, 10, 1) == 0  # back up after the meeting started
    assert svc._bus.events == []


def test_rescheduled_event_fires_again(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    assert tick(clock, svc, 9, 50) == 1
    conn.execute(
        "UPDATE events SET start_utc='2026-12-14T11:00:00Z', end_utc='2026-12-14T12:00:00Z' "
        "WHERE google_id='g1'"
    )
    assert tick(clock, svc, 10, 5) == 0
    assert tick(clock, svc, 10, 50) == 1
    assert svc._bus.events[-1].data["start"] == "2026-12-14T11:00:00Z"


def test_all_day_transparent_past_and_other_calendars_never_fire(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "allday", LOCAL_11, all_day=1, start_date="2026-12-14", end_date="2026-12-15")
    insert_event(conn, "free", LOCAL_11, transparent=1)
    insert_event(conn, "past", utc(9, 40), utc(10, 40))
    insert_event(conn, "other", LOCAL_11, cal="removed@group")
    assert tick(clock, svc, 9, 55) == 0
    assert svc._bus.events == []


def test_same_google_id_in_two_calendars_fires_once(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path, calendar_ids=["primary", "team"])
    insert_event(conn, "g1", LOCAL_11, cal="team", title="De equipo")
    insert_event(conn, "g1", LOCAL_11, cal="primary", title="Primaria")
    assert tick(clock, svc, 9, 55) == 1
    assert svc._bus.events[0].data["calendar_id"] == "primary"


def insert_email(conn, sender, subject, received, level="normal", **over):
    cols = {
        "account": "personal",
        "uidvalidity": 1,
        "uid": conn.execute("SELECT COALESCE(MAX(uid), 0) + 1 FROM emails").fetchone()[0],
        "from_addr": sender,
        "from_name": "Ana",
        "subject": subject,
        "level": level,
        "reason": "default",
        "received_at": received,
        "ingested_at": received,
    }
    cols.update(over)
    conn.execute(
        f"INSERT INTO emails({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(cols.values())
    )


def test_related_emails_attendee_mail_first(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11, title="Revisión trimestral", attendees='["ana@example.com"]')
    insert_email(conn, "ana@example.com", "Uno", "2026-12-13T10:00:00Z")
    insert_email(conn, "ana@example.com", "Dos", "2026-12-13T11:00:00Z")
    insert_email(conn, "otro@example.com", "Revisión de cuentas", "2026-12-13T12:00:00Z")
    tick(clock, svc, 9, 55)
    related = svc._bus.events[0].data["related_emails"]
    assert [r["subject"] for r in related][:2] == ["Dos", "Uno"]
    assert related[-1]["subject"] == "Revisión de cuentas"


def test_related_emails_empty_without_mail(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    tick(clock, svc, 9, 55)
    assert svc._bus.events[0].data["related_emails"] == []


def test_bus_full_removes_dedupe_row_and_next_tick_retries(settings, clock, tmp_path, conn, caplog):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    svc._bus.full = True
    caplog.set_level(logging.WARNING, logger="app.agenda.starting")
    assert tick(clock, svc, 9, 55) == 0
    assert conn.execute("SELECT COUNT(*) FROM calendar_notified").fetchone()[0] == 0
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    svc._bus.full = False
    assert tick(clock, svc, 9, 56) == 1
    assert conn.execute("SELECT COUNT(*) FROM calendar_notified").fetchone()[0] == 1


def test_disabling_the_only_rule_removes_the_lead_and_stops_publishing(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    assert svc.lead_minutes == {10}
    insert_event(conn, "g1", LOCAL_11)
    app.state.rules.set_enabled("r10", False)
    asyncio.run(svc.on_ruleset(app.state.rules.current))
    assert svc.lead_minutes == frozenset()
    assert tick(clock, svc, 9, 55) == 0
    assert svc._bus.events == []


def test_dedupe_row_is_committed_before_publish(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    seen = []
    real = svc._bus.publish

    def spy(event):
        seen.append(conn.execute("SELECT COUNT(*) FROM calendar_notified").fetchone()[0])
        real(event)

    svc._bus.publish = spy
    tick(clock, svc, 9, 55)
    assert seen == [1]


def test_tick_runs_the_start_check_after_sync(settings, clock, tmp_path, conn, monkeypatch):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    order = []
    monkeypatch.setattr(svc, "sync_due", lambda now: order.append("due") or False)
    real = starting.publish_due

    async def spy(service, now):
        order.append("publish")
        return await real(service, now)

    monkeypatch.setattr(starting, "publish_due", spy)
    clock.now = utc(9, 55)
    asyncio.run(svc.tick(clock.now))
    assert order == ["due", "publish"] and len(svc._bus.events) == 1


def test_tick_rereads_the_clock_after_a_slow_sync(settings, clock, tmp_path, conn):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    clock.now = utc(9, 55)
    monkey_now = clock.now
    svc.sync_due = lambda now: True

    async def slow_sync():
        clock.now = utc(10, 1)  # the meeting started while syncing
        return True

    svc.sync = slow_sync
    asyncio.run(svc.tick(monkey_now))
    assert svc._bus.events == []


def test_related_failure_still_publishes_and_next_pair_proceeds(
    settings, clock, tmp_path, conn, monkeypatch, caplog
):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    insert_event(conn, "g2", LOCAL_11 + dt.timedelta(minutes=5), title="Otra")

    def boom(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(starting.store, "related_for", boom)
    with caplog.at_level(logging.WARNING):
        assert tick(clock, svc, 9, 55) == 2
    assert [e.data["event_id"] for e in svc._bus.events] == ["g1", "g2"]
    assert all(e.data["related_emails"] == [] for e in svc._bus.events)
    assert "related" in caplog.text


def test_failed_unmark_is_logged(settings, clock, tmp_path, conn, monkeypatch, caplog):
    app, svc = build(settings, clock, tmp_path)
    insert_event(conn, "g1", LOCAL_11)
    svc._bus.full = True

    def boom(*a, **k):
        raise RuntimeError("unmark exploded")

    monkeypatch.setattr(starting.store, "unmark_notified", boom)
    with caplog.at_level(logging.ERROR):
        assert tick(clock, svc, 9, 55) == 0
    assert "could not unmark" in caplog.text and "g1" in caplog.text and "unmark exploded" in caplog.text


def test_disabled_service_publishes_nothing(settings, clock, tmp_path, conn):
    app, svc = make_app(settings, clock, tmp_path, {}, calendar=False)
    clock.now = utc(9, 55)
    asyncio.run(svc.tick(clock.now))
    assert svc._bus.events == []


def test_dataclass_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        up().title = "x"  # type: ignore[misc]


def test_upcoming_query_plan_uses_start_index(settings, clock, tmp_path):
    app, _ = build(settings, clock, tmp_path)
    c = db.connect(settings.db_path)
    plan = " ".join(
        r[3]
        for r in c.execute(
            "EXPLAIN QUERY PLAN " + starting.store.UPCOMING_SQL,
            {"now": "a", "horizon": "b", "ids": "[]"},
        )
    )
    c.close()
    assert "ix_events_start" in plan and "TEMP B-TREE" not in plan
