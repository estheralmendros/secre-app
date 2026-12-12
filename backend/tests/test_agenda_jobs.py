"""calendar:tick and calendar:prune jobs (specs/calendar/prd2.md section 7)."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging

from app.agenda import plugin
from app.rules.registry import JobContext, default_registry
from app.timeutil import MADRID, iso_utc


def job_ctx(app, clock, services=None):
    return JobContext(
        now=clock().astimezone(MADRID),
        settings=app.state.settings,
        pool=app.state.pool,
        bus=app.state.bus,
        notifier=app.state.notifier,
        http=app.state.ntfy_http,
        services=services if services is not None else {},
    )


def insert_event(conn, google_id, end):
    conn.execute(
        "INSERT INTO events(calendar_id, google_id, start_utc, end_utc, synced_at) "
        "VALUES ('primary', ?, ?, ?, ?)",
        (google_id, end, end, end),
    )


def insert_notified(conn, google_id, at):
    conn.execute(
        "INSERT INTO calendar_notified(google_id, start_utc, minutes_before, notified_at) "
        "VALUES (?, ?, 30, ?)",
        (google_id, at, at),
    )


def test_jobs_are_registered():
    jobs = default_registry().jobs
    assert jobs["calendar:tick"].every_s == 60 and jobs["calendar:tick"].run is plugin.tick_job
    assert jobs["calendar:prune"].cron == "55 3 * * *" and jobs["calendar:prune"].run is plugin.prune_job


def test_prune_91_days_deleted_89_kept(app, clock, conn, caplog):
    now = clock()
    old, fresh = iso_utc(now - dt.timedelta(days=91)), iso_utc(now - dt.timedelta(days=89))
    insert_event(conn, "old", old)
    insert_event(conn, "fresh", fresh)
    insert_notified(conn, "old", old)
    insert_notified(conn, "fresh", fresh)
    conn.execute("INSERT INTO calendar_sync_state VALUES ('primary', '2020-01-01T00:00:00Z', 1)")
    caplog.set_level(logging.INFO, logger="app.agenda.plugin")
    asyncio.run(plugin.prune_job(job_ctx(app, clock)))
    assert [r[0] for r in conn.execute("SELECT google_id FROM events")] == ["fresh"]
    assert [r[0] for r in conn.execute("SELECT google_id FROM calendar_notified")] == ["fresh"]
    assert conn.execute("SELECT COUNT(*) FROM calendar_sync_state").fetchone()[0] == 1
    assert "calendar prune done {'events': 1, 'calendar_notified': 1}" in caplog.text


def test_tick_job_without_service_returns():
    class Ctx:
        services = {}
        now = None

    asyncio.run(plugin.tick_job(Ctx()))


def test_tick_job_calls_enabled_service_only():
    calls = []

    class Svc:
        def __init__(self, enabled):
            self.enabled = enabled

        async def tick(self, now):
            calls.append(now)

    class Ctx:
        now = "T"

        def __init__(self, svc):
            self.services = {"calendar": svc}

    asyncio.run(plugin.tick_job(Ctx(Svc(False))))
    assert calls == []
    asyncio.run(plugin.tick_job(Ctx(Svc(True))))
    assert calls == ["T"]
