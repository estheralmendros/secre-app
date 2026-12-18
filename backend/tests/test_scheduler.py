import asyncio
import contextlib
import datetime as dt
import logging
from unittest.mock import AsyncMock, MagicMock

from apscheduler.triggers.cron import CronTrigger

from app import builtin_jobs
from app.bus import BusFull, EventBus
from app.rules.registry import JobContext, Registry
from app.scheduler import AssistantScheduler
from app.timeutil import MADRID
from tests.rules_helpers import registry_with_actions
from tests.rules_runtime import build_app, runs

TEXT = 'id: r\nwhen:\n  schedule:\n    cron: "{cron}"\nthen:\n  - test.record: {{}}\n'


def rule(cron="30 7 * * *", extra=""):
    return extra + TEXT.format(cron=cron)


class CaptureBus:
    def __init__(self):
        self.events = []

    def publish(self, event):
        self.events.append(event)


def state(conn):
    return dict(conn.execute("SELECT job_id, last_fire_at FROM schedule_state").fetchall())


def make(settings, clock, files=None, registry=None):
    app = build_app(settings, clock, {"r": rule()} if files is None else files, registry)
    sched = app.state.scheduler
    sched.bus = CaptureBus()
    return app, sched


def set_state(conn, job, stamp):
    conn.execute("INSERT INTO schedule_state VALUES (?, ?)", (job, stamp))


def at(h, m, day=9):  # Madrid time in December = UTC + 1
    return dt.datetime(2026, 12, day, h - 1, m, tzinfo=dt.UTC)


async def started(app, sched):
    await sched.rebuild(app.state.ruleset)


def test_catch_up_within_an_hour_fires_one_late_event_with_a_late_run(settings, clock, conn):
    clock.now = at(8, 10)
    app, sched = make(settings, clock)
    set_state(conn, "rule:r", "2026-12-08T06:30:00Z")  # 07:30 yesterday, Madrid

    async def go():
        await started(app, sched)
        await sched.catch_up()
        assert len(sched.bus.events) == 1
        ev = sched.bus.events[0]
        assert ev.type == "schedule" and ev.device_id is None and ev.ts == clock()
        assert ev.data == {"rule_id": "r", "scheduled_for": "2026-12-09T06:30:00Z", "late": True}
        await app.state.runner.handle_event(ev)

    asyncio.run(go())
    assert [r["late"] for r in runs(conn, "r")] == [1]
    assert state(conn)["rule:r"] == "2026-12-09T07:10:00Z"


def test_catch_up_coalesces_several_missed_times_into_one(settings, clock, conn):
    clock.now = at(8, 10)
    app, sched = make(settings, clock, {"r": rule(cron="*/15 * * * *")})
    set_state(conn, "rule:r", "2026-12-09T05:50:00Z")  # 06:50Z: missed 07:00, :15, :30, :45 (Z)

    async def go():
        await started(app, sched)
        await sched.catch_up()

    asyncio.run(go())
    assert [e.data["scheduled_for"] for e in sched.bus.events] == ["2026-12-09T07:00:00Z"]


def test_catch_up_after_more_than_an_hour_skips_with_a_warning(settings, clock, conn, caplog):
    clock.now = at(9, 0)
    app, sched = make(settings, clock)
    set_state(conn, "rule:r", "2026-12-08T06:30:00Z")
    caplog.set_level(logging.WARNING, logger="app.scheduler")

    async def go():
        await started(app, sched)
        await sched.catch_up()

    asyncio.run(go())
    assert sched.bus.events == []
    assert "missed run skipped job=rule:r scheduled_for=2026-12-09T06:30:00Z" in caplog.text
    assert state(conn)["rule:r"] == "2026-12-09T08:00:00Z"
    assert runs(conn) == []


def test_catch_up_without_a_state_row_sets_it_to_now_and_fires_nothing(settings, clock, conn):
    clock.now = at(8, 10)
    app, sched = make(settings, clock)

    async def go():
        await started(app, sched)
        await sched.catch_up()

    asyncio.run(go())
    assert sched.bus.events == []
    assert state(conn) == dict.fromkeys(
        ("rule:r", "builtin:backup", "builtin:prune", "email:prune", "calendar:prune"),
        "2026-12-09T07:10:00Z",
    )


def test_nothing_missed_leaves_the_state_alone(settings, clock, conn):
    clock.now = at(8, 10)
    app, sched = make(settings, clock)
    set_state(conn, "rule:r", "2026-12-09T06:30:00Z")  # fired on time today

    async def go():
        await started(app, sched)
        await sched.catch_up()

    asyncio.run(go())
    assert sched.bus.events == []
    assert state(conn)["rule:r"] == "2026-12-09T06:30:00Z"


def test_a_rebuild_never_catches_up(settings, clock, conn):
    clock.now = at(8, 10)
    app, sched = make(settings, clock)
    set_state(conn, "rule:r", "2026-12-08T06:30:00Z")
    asyncio.run(started(app, sched))
    assert sched.bus.events == []
    assert state(conn)["rule:r"] == "2026-12-08T06:30:00Z"


def test_fire_publishes_the_event_and_upserts_state(settings, clock, conn):
    app, sched = make(settings, clock)
    asyncio.run(sched.fire_rule("r", at(7, 30)))
    (ev,) = sched.bus.events
    assert ev.data == {"rule_id": "r", "scheduled_for": "2026-12-09T06:30:00Z", "late": False}
    assert state(conn) == {"rule:r": "2026-12-09T07:00:00Z"}
    assert runs(conn) == []  # the runner, not the scheduler, writes the run


def test_a_full_bus_drops_the_fire_but_explains_it_in_the_history(settings, clock, conn, caplog):
    app, _ = make(settings, clock)
    touches = []
    sched = AssistantScheduler(
        EventBus(maxsize=1), app.state.pool, clock, app.state.registry, touch=lambda *t: touches.append(t)
    )

    async def go():
        sched.bus.publish(MagicMock(spec=[]))  # fills the queue
        await sched.fire_rule("r", at(7, 30))

    caplog.set_level(logging.ERROR, logger="app.scheduler")
    asyncio.run(go())
    (run,) = runs(conn, "r")
    assert run["status"] == "error" and run["error"] == "dropped: event queue full"
    assert conn.execute("SELECT COUNT(*) FROM rule_events").fetchone()[0] == 1
    assert state(conn) == {"rule:r": "2026-12-09T07:00:00Z"}
    assert "scheduled event dropped (bus full) job=rule:r" in caplog.text
    assert touches == [("runs",)]


def test_disabled_rules_have_no_job_and_cron_edits_replace_it(settings, clock, conn):
    files = {
        "r": rule(),
        "off": rule().replace("id: r", "id: off").replace("id: off", "id: off\nenabled: false"),
    }
    app, sched = make(settings, clock, files)

    async def go():
        loop = asyncio.get_running_loop()
        app.state.loop = loop
        await started(app, sched)
        sched.start(catch_up=False)
        try:
            assert sched.rule_job_ids() == ["rule:r"]
            assert {j.id for j in sched._scheduler.get_jobs()} >= {"rule:r"}
            assert "rule:off" not in {j.id for j in sched._scheduler.get_jobs()}
            assert sched.next_run("off") is None
            assert sched.next_run("r") == at(7, 30, day=10).astimezone(
                dt.UTC
            )  # 08:10 Madrid already passed today
            # edit through the store (what PUT does): the job follows the new cron
            await asyncio.to_thread(app.state.rules.write_rule, "r", rule(cron="15 9 * * *"))
            assert sched.next_run("r").astimezone(dt.UTC) == dt.datetime(2026, 12, 9, 8, 15, tzinfo=dt.UTC)
            job = sched._scheduler.get_job("rule:r")
            assert "hour='9'" in str(job.trigger) and "minute='15'" in str(job.trigger)
            # toggling it off removes the job
            await asyncio.to_thread(app.state.rules.set_enabled, "r", False)
            assert sched.rule_job_ids() == []
            assert sched._scheduler.get_job("rule:r") is None
        finally:
            await sched.shutdown()
        assert not sched.running

    asyncio.run(go())


async def ticked(sched):
    """Ids of the test jobs a tick ran (default_registry() also has calendar:tick)."""
    return [j for j in await sched.tick() if j.startswith("test:")]


def job_registry(calls):
    reg = registry_with_actions()

    async def ping(ctx):
        calls.append(ctx.now)

    reg.register_job("test:interval", ping, every_s=60)
    reg.register_job("test:cron", ping, cron="30 7 * * *")
    reg.register_job("test:nocatch", ping, cron="30 7 * * *", catch_up=False)
    return reg


def test_interval_job_runs_after_the_clock_advances_60s_and_writes_no_rule_runs(settings, clock, conn):
    calls = []
    app, sched = make(settings, clock, {}, job_registry(calls))

    async def go():
        sched.start(catch_up=False)
        try:
            assert await ticked(sched) == []
            clock.advance(seconds=59)
            assert await ticked(sched) == []
            clock.advance(seconds=1)
            assert await ticked(sched) == ["test:interval"]
            assert len(calls) == 1
            assert await ticked(sched) == []  # next one is 60 s later
            clock.advance(seconds=60)
            assert await ticked(sched) == ["test:interval"]
            assert [j.id for j in sched._scheduler.get_jobs() if j.id == "test:interval"]
        finally:
            await sched.shutdown()

    asyncio.run(go())
    assert len(calls) == 2
    assert runs(conn) == []
    assert "test:interval" not in state(conn)  # interval jobs are not tracked: no catch-up


def test_cron_job_gets_the_startup_catch_up_and_writes_no_rule_runs(settings, clock, conn):
    calls = []
    clock.now = at(8, 10)
    app, sched = make(settings, clock, {}, job_registry(calls))
    for job in ("test:cron", "test:nocatch"):
        set_state(conn, job, "2026-12-08T06:30:00Z")

    asyncio.run(sched.catch_up())
    assert len(calls) == 1  # test:cron only; catch_up=False jobs are skipped
    assert runs(conn) == []
    assert state(conn)["test:cron"] == "2026-12-09T07:10:00Z"
    assert state(conn)["test:nocatch"] == "2026-12-08T06:30:00Z"


def test_a_failing_job_is_logged_and_does_not_stop_the_scheduler(settings, clock, conn, caplog):
    reg = registry_with_actions()

    async def boom(ctx):
        raise RuntimeError("x")

    reg.register_job("test:boom", boom, cron="30 7 * * *")
    app, sched = make(settings, clock, {}, reg)
    caplog.set_level(logging.ERROR, logger="app.scheduler")
    asyncio.run(sched.fire_job("test:boom"))
    assert "job failed job=test:boom" in caplog.text
    assert "test:boom" in state(conn)


def test_numeric_day_of_week_is_rejected_pointing_to_day_names(settings, clock):
    app, _ = make(settings, clock)
    (settings.rules_dir / "bad.yml").write_text(rule(cron="30 7 * * 1-5").replace("id: r", "id: bad"))
    app.state.rules.reload()
    (err,) = app.state.rules.current.errors
    assert "mon..sun" in err.error


def test_default_registry_has_the_builtin_jobs():
    jobs = registry_with_actions().jobs
    assert jobs["builtin:backup"].cron == "30 3 * * *"
    assert jobs["builtin:prune"].cron == "45 3 * * *"


# --- prune --------------------------------------------------------------------------------------------


def seed_history(conn):
    old, new = "2026-09-01T00:00:00Z", "2026-12-01T00:00:00Z"  # now is 2026-12-09: 99 d and 8 d ago
    for ts in (old, new):
        conn.execute("INSERT INTO rule_events (event, ts) VALUES ('{}', ?)", (ts,))
        eid = conn.execute("SELECT MAX(id) FROM rule_events").fetchone()[0]
        conn.execute("INSERT INTO rule_runs (rule, event_id, status, ts) VALUES ('r', ?, 'ok', ?)", (eid, ts))
        conn.execute(
            "INSERT INTO access_log (ts, method, path, status, duration_ms) VALUES (?, 'GET', '/x', 200, 1)",
            (ts,),
        )
    conn.execute(
        "INSERT INTO rule_events (event, ts) VALUES ('{}', '2026-10-01T00:00:00Z')"
    )  # no runs at all
    conn.execute("INSERT INTO rule_events (event, ts) VALUES ('{}', '2026-12-09T06:59:00Z')")  # just handled


def count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_prune_removes_old_rows_keeps_new_and_orphan_events(conn, clock):
    seed_history(conn)
    counts = builtin_jobs.prune(conn, clock(), 90)
    assert counts["rule_runs"] == 1 and counts["access_log"] == 1
    assert count(conn, "rule_runs") == 1 and count(conn, "access_log") == 1
    stamps = [r[0] for r in conn.execute("SELECT ts FROM rule_events ORDER BY ts")]
    # the old event with its run, and the old event without runs, are gone; the referenced one and the
    # event handled a minute ago (its runs may not be committed yet) stay
    assert stamps == ["2026-12-01T00:00:00Z", "2026-12-09T06:59:00Z"]


def test_prune_deletes_in_batches(conn, clock, monkeypatch):
    monkeypatch.setattr(builtin_jobs, "BATCH", 2)
    for _ in range(7):
        conn.execute(
            "INSERT INTO access_log (ts, method, path, status, duration_ms) "
            "VALUES ('2026-01-01T00:00:00Z', 'GET', '/', 200, 1)"
        )
    statements = []
    conn.set_trace_callback(statements.append)
    assert builtin_jobs.prune(conn, clock(), 90)["access_log"] == 7
    conn.set_trace_callback(None)
    assert statements.count("BEGIN IMMEDIATE") >= 4 + 3  # 4 access_log batches + one per other table


def test_prune_pairing_codes_used_or_expired_for_more_than_a_day(conn, clock):
    rows = [  # code_hash, created, expires, used
        ("a", "2026-12-07T00:00:00Z", "2026-12-07T00:05:00Z", None),  # expired 2 days ago
        ("b", "2026-12-09T06:00:00Z", "2026-12-09T06:05:00Z", "2026-12-09T06:01:00Z"),  # used an hour ago
        ("c", "2026-12-09T06:50:00Z", "2026-12-09T06:55:00Z", None),  # expired recently
        ("d", "2026-12-09T06:58:00Z", "2026-12-09T07:03:00Z", None),  # still valid
    ]
    for h, created, expires, used in rows:
        conn.execute(
            "INSERT INTO pairing_codes (code_hash, device_name, created_at, expires_at, used_at) "
            "VALUES (?, 'd', ?, ?, ?)",
            (h, created, expires, used),
        )
    builtin_jobs.prune(conn, clock(), 90)
    left = {r[0] for r in conn.execute("SELECT code_hash FROM pairing_codes")}
    assert left == {"b", "c", "d"}
    conn.execute(
        "UPDATE pairing_codes SET used_at='2026-12-07T00:00:00Z', expires_at='2026-12-09T08:00:00Z' "
        "WHERE code_hash='d'"
    )
    builtin_jobs.prune(conn, clock(), 90)  # used more than a day ago, even if not expired
    assert {r[0] for r in conn.execute("SELECT code_hash FROM pairing_codes")} == {"b", "c"}


# --- backup job ---------------------------------------------------------------------------------------


def job_ctx(settings, clock, notifier):
    return JobContext(
        now=clock(), settings=settings, pool=MagicMock(), bus=None, notifier=notifier, http=MagicMock()
    )


def test_a_failing_backup_alerts_exactly_once_in_spanish(settings, clock):
    notifier = MagicMock(alert=AsyncMock())
    asyncio.run(builtin_jobs.backup_job(job_ctx(settings, clock, notifier)))  # backup dir not configured
    notifier.alert.assert_awaited_once()
    title, body = notifier.alert.await_args.args
    assert title == "Copia de seguridad fallida" and "no está configurada" in body


def test_an_unexpected_backup_exception_alerts_once(settings, clock, monkeypatch):
    notifier = MagicMock(alert=AsyncMock())

    def boom(*a, **kw):
        raise RuntimeError("secret detail")

    monkeypatch.setattr("app.backup.run_backup", boom)
    asyncio.run(builtin_jobs.backup_job(job_ctx(settings, clock, notifier)))
    notifier.alert.assert_awaited_once()
    assert "secret detail" not in notifier.alert.await_args.args[1]


def test_a_successful_backup_does_not_alert(settings, clock, monkeypatch):
    notifier = MagicMock(alert=AsyncMock())
    monkeypatch.setattr("app.backup.run_backup", lambda s, now: "ok")
    asyncio.run(builtin_jobs.backup_job(job_ctx(settings, clock, notifier)))
    notifier.alert.assert_not_awaited()


class CountingSlot:
    def __init__(self):
        self.entered = 0

    def __call__(self):
        @contextlib.asynccontextmanager
        async def slot():
            self.entered += 1
            yield

        return slot()


class FullBus:
    def publish(self, event):
        raise BusFull()


def test_scheduler_db_work_takes_a_db_slot(app, clock):
    slot = CountingSlot()
    sched = AssistantScheduler(FullBus(), app.state.pool, clock, app.state.registry, slot=slot)
    asyncio.run(sched.fire_rule("r", clock()))  # dropped event row + schedule_state upsert
    assert slot.entered == 2
    asyncio.run(sched.catch_up())  # schedule_state read
    assert slot.entered >= 3


def test_prune_job_takes_the_db_slot_of_its_context(app, settings, clock):
    slot = CountingSlot()
    ctx = JobContext(
        now=clock(),
        settings=settings,
        pool=app.state.pool,
        bus=None,
        notifier=MagicMock(),
        http=MagicMock(),
        db_slot=slot,
    )
    asyncio.run(builtin_jobs.prune_job(ctx))
    assert slot.entered == 1


T0 = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)


class CountingTrigger:
    def __init__(self, cron):
        self.inner = CronTrigger.from_crontab(cron, timezone=MADRID)
        self.calls = 0

    def get_next_fire_time(self, previous, now):
        self.calls += 1
        return self.inner.get_next_fire_time(previous, now)


def test_latest_missed_is_bounded_after_a_long_outage():
    now = T0
    trigger = CountingTrigger("* * * * *")
    latest = AssistantScheduler._latest_missed(trigger, now - dt.timedelta(days=60), now)
    assert latest == now  # the minute boundary itself
    assert trigger.calls <= 70


def test_latest_missed_reports_an_old_missed_run_with_one_extra_call():
    now = T0 + dt.timedelta(hours=6)
    trigger = CountingTrigger("30 7 * * *")  # daily 07:30 Madrid = 06:30Z; last run 3 days ago
    last = dt.datetime(2026, 12, 6, 6, 30, tzinfo=dt.UTC)
    missed = AssistantScheduler._latest_missed(trigger, last, now)
    assert missed is not None and missed <= now - dt.timedelta(hours=1)
    assert trigger.calls <= 3


def test_shutdown_cancels_and_awaits_running_job_tasks(app, clock):
    state = {"cancelled": False}

    async def slow(ctx):
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise

    registry = Registry()
    registry.register_job("test:slow", slow, every_s=3600)

    async def go():
        sched = AssistantScheduler(
            MagicMock(), app.state.pool, clock, registry, job_context=lambda now: MagicMock()
        )
        sched.start(catch_up=False)
        job = asyncio.create_task(sched.fire_job("test:slow"))
        await asyncio.sleep(0.05)
        await sched.shutdown()
        assert state["cancelled"]
        await asyncio.gather(job, return_exceptions=True)

    asyncio.run(go())
