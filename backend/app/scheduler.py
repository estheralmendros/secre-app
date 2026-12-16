"""In-process scheduler (prd2 section 7): APScheduler 3.x ``AsyncIOScheduler`` + startup catch-up.

Everything that decides something is a plain method driven by the injected clock, so tests call
``fire_rule``, ``fire_job``, ``catch_up`` and ``tick`` directly and never wait for real cron times:

- ``rebuild(ruleset)``: ``rule:*`` jobs follow the rule set (hook of ``app.state.ruleset_hooks``).
- ``fire_rule(rule_id, scheduled_for, late)``: publishes the ``schedule`` event, upserts ``schedule_state``.
- ``fire_job(job_id)``: runs a registered job (cron jobs also upsert ``schedule_state``).
- ``catch_up(now)``: the startup-only catch-up. ``start()`` runs it once, in the background.
- ``tick(now)``: test seam for interval jobs. APScheduler fires ``IntervalTrigger`` jobs on real time;
  ``tick`` runs every interval job whose due time (last run or start + ``every_s``, by the injected
  clock) has passed, so "every_s=60 runs after FakeClock advances 60 s" is deterministic.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
from collections.abc import Callable
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app import db
from app.bus import BusFull, Event, EventBus
from app.changes import Touch, no_touch
from app.rules.loader import RuleSet
from app.rules.registry import JobContext, JobSpec, Registry
from app.rules.runner import insert_rule_event, insert_rule_run
from app.timeutil import MADRID, iso_utc, parse_iso

log = logging.getLogger(__name__)

RULE_PREFIX = "rule:"
CATCH_UP_MAX_AGE = dt.timedelta(hours=1)
DROPPED = "dropped: event queue full"


class AssistantScheduler:
    def __init__(
        self,
        bus: EventBus,
        pool: db.ConnectionPool,
        clock: Callable[[], dt.datetime],
        registry: Registry,
        *,
        job_context: Callable[[dt.datetime], JobContext] | None = None,
        slot: Callable[[], Any] | None = None,
        touch: Touch = no_touch,
    ):
        """``slot`` returns an async context manager reserving a pooled connection (``api.deps.db_slot``);
        every pooled borrow made here waits for it, like requests do. Without it nothing is awaited."""
        self.bus = bus
        self.pool = pool
        self._clock = clock
        self._registry = registry
        self._job_context = job_context
        self._slot = slot or contextlib.nullcontext
        self._touch = touch
        self._job_tasks: set[asyncio.Task] = set()  # running registered jobs, cancelled on shutdown
        self._scheduler: AsyncIOScheduler | None = None
        self._ruleset = RuleSet()
        self._rule_triggers: dict[str, CronTrigger] = {}
        self._interval_due: dict[str, dt.datetime] = {}
        self._catch_up_task: asyncio.Task | None = None

    # --- lifecycle -----------------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._scheduler is not None and self._scheduler.running

    def start(self, *, catch_up: bool = True) -> None:
        """Start APScheduler (needs the running loop) and, in the background, the startup catch-up."""
        if self.running:
            return
        self._scheduler = AsyncIOScheduler(
            timezone=MADRID,
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 60},
        )
        now = self._clock()
        for spec in self._registry.jobs.values():
            if spec.cron is not None:
                trigger = CronTrigger.from_crontab(spec.cron, timezone=MADRID)
                self._scheduler.add_job(self.fire_job, trigger, args=[spec.job_id], id=spec.job_id)
            else:
                self._interval_due[spec.job_id] = now + dt.timedelta(seconds=spec.every_s)
                self._scheduler.add_job(
                    self._run_interval,
                    IntervalTrigger(seconds=spec.every_s, timezone=MADRID),
                    args=[spec.job_id],
                    id=spec.job_id,
                )
        self._add_rule_jobs()
        self._scheduler.start()
        if catch_up:
            self._catch_up_task = asyncio.create_task(self._catch_up_logged())

    async def shutdown(self) -> None:
        task, self._catch_up_task = self._catch_up_task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        scheduler, self._scheduler = self._scheduler, None
        if scheduler is not None and scheduler.running:
            scheduler.shutdown(wait=False)
        jobs = list(self._job_tasks)
        for job in jobs:  # a job coroutine left running would be destroyed unawaited when the loop closes
            job.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)

    async def _catch_up_logged(self) -> None:
        try:
            await self.catch_up()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("startup catch-up failed")

    # --- rule jobs -----------------------------------------------------------------------------------

    async def rebuild(self, ruleset: RuleSet) -> None:
        """Hook for ``app.state.ruleset_hooks``: replace every ``rule:*`` job. No catch-up here."""
        self._ruleset = ruleset
        self._rule_triggers = self._triggers_for(ruleset)
        if self._scheduler is not None and self._scheduler.running:
            for job in self._scheduler.get_jobs():
                if job.id.startswith(RULE_PREFIX):
                    job.remove()
            self._add_rule_jobs()

    @staticmethod
    def _triggers_for(ruleset: RuleSet) -> dict[str, CronTrigger]:
        from zoneinfo import ZoneInfo

        out: dict[str, CronTrigger] = {}
        for rule in ruleset.rules:
            if rule.enabled and rule.when.name == "schedule":
                tz = ZoneInfo(rule.when.params.get("timezone", "Europe/Madrid"))
                out[rule.id] = CronTrigger.from_crontab(rule.when.params["cron"], timezone=tz)
        return out

    def _add_rule_jobs(self) -> None:
        for rule_id, trigger in self._rule_triggers.items():
            self._scheduler.add_job(
                self._run_rule_job, trigger, args=[rule_id], id=RULE_PREFIX + rule_id, replace_existing=True
            )

    def rule_job_ids(self) -> list[str]:
        return sorted(RULE_PREFIX + rule_id for rule_id in self._rule_triggers)

    def next_run(self, rule_id: str) -> dt.datetime | None:
        """Next scheduled fire time (aware) of an enabled schedule rule, else None. By the injected clock."""
        trigger = self._rule_triggers.get(rule_id)
        return None if trigger is None else trigger.get_next_fire_time(None, self._clock())

    async def _run_rule_job(self, rule_id: str) -> None:
        # Cron has minute resolution; APScheduler does not say which time it fired for (misfire <= 60 s).
        scheduled = self._clock().replace(second=0, microsecond=0)
        await self.fire_rule(rule_id, scheduled)

    async def fire_rule(self, rule_id: str, scheduled_for: dt.datetime, late: bool = False) -> None:
        now = self._clock()
        event = Event(
            type="schedule",
            ts=now,
            device_id=None,
            data={"rule_id": rule_id, "scheduled_for": iso_utc(scheduled_for), "late": late},
        )
        job_id = RULE_PREFIX + rule_id
        try:
            self.bus.publish(event)
        except BusFull:
            log.error("scheduled event dropped (bus full) job=%s", job_id)
            await self._db(self._record_dropped, event, rule_id, now, late)
            self._touch("runs")
        await self._db(self._upsert_state, job_id, now)

    def _record_dropped(self, event: Event, rule_id: str, now: dt.datetime, late: bool) -> None:
        with self.pool.connection() as conn, db.transaction(conn):
            event_id = insert_rule_event(conn, event, now)
            insert_rule_run(
                conn, rule=rule_id, event_id=event_id, status="error", ts=now, late=late, error=DROPPED
            )

    # --- registered jobs -----------------------------------------------------------------------------

    async def fire_job(self, job_id: str) -> None:
        spec = self._registry.jobs[job_id]
        await self._call_job(spec)
        if spec.cron is not None:
            await self._db(self._upsert_state, job_id, self._clock())

    async def _call_job(self, spec: JobSpec) -> None:
        if self._job_context is None:
            raise RuntimeError("scheduler has no job_context: cannot run registered jobs")
        task = asyncio.current_task()
        if task is not None:
            self._job_tasks.add(task)
        try:
            await spec.run(self._job_context(self._clock().astimezone(MADRID)))
        except Exception:
            log.exception("job failed job=%s", spec.job_id)
        finally:
            if task is not None:
                self._job_tasks.discard(task)

    async def _run_interval(self, job_id: str) -> None:
        spec = self._registry.jobs[job_id]
        self._interval_due[job_id] = self._clock() + dt.timedelta(seconds=spec.every_s)
        await self._call_job(spec)

    async def tick(self, now: dt.datetime | None = None) -> list[str]:
        """Run every interval job that is due by the clock; returns their ids (test seam, see module doc)."""
        now = now or self._clock()
        ran = []
        for job_id, due in list(self._interval_due.items()):
            if now >= due:
                await self._run_interval(job_id)
                ran.append(job_id)
        return ran

    # --- catch-up ------------------------------------------------------------------------------------

    async def catch_up(self, now: dt.datetime | None = None) -> None:
        """Startup only: fire once (late) for the most recent missed time if <= 1 h old, else skip."""
        now = now or self._clock()
        states = await self._db(self._read_states)
        targets: list[tuple[str, CronTrigger]] = [
            (RULE_PREFIX + rule_id, trigger) for rule_id, trigger in self._rule_triggers.items()
        ]
        for spec in self._registry.jobs.values():
            if spec.cron is not None and spec.catch_up:
                targets.append((spec.job_id, CronTrigger.from_crontab(spec.cron, timezone=MADRID)))
        for job_id, trigger in targets:
            last = states.get(job_id)
            if last is None:
                await self._db(self._upsert_state, job_id, now)
                continue
            missed = self._latest_missed(trigger, last, now)
            if missed is None:
                continue
            if now - missed <= CATCH_UP_MAX_AGE:
                if job_id.startswith(RULE_PREFIX):
                    await self.fire_rule(job_id[len(RULE_PREFIX) :], missed, late=True)
                else:
                    await self.fire_job(job_id)
            else:
                log.warning("missed run skipped job=%s scheduled_for=%s", job_id, iso_utc(missed))
                await self._db(self._upsert_state, job_id, now)

    @staticmethod
    def _latest_missed(trigger: CronTrigger, last: dt.datetime, now: dt.datetime) -> dt.datetime | None:
        """Most recent scheduled time t with last < t <= now.

        Only the last ``CATCH_UP_MAX_AGE`` is walked fire by fire (a per-minute cron after weeks of
        downtime would otherwise block the loop). When nothing falls in that window, one lookup from
        ``last`` still reports an older missed time, which the caller skips."""
        step = dt.timedelta(seconds=1)
        start = max(last, now - CATCH_UP_MAX_AGE)
        latest = None
        t = trigger.get_next_fire_time(None, start + step)
        while t is not None and t <= now:
            latest = t
            t = trigger.get_next_fire_time(latest, latest + step)
        if latest is None and start > last:
            t = trigger.get_next_fire_time(None, last + step)
            if t is not None and t <= now:
                return t
        return latest

    # --- schedule_state ------------------------------------------------------------------------------

    async def _db(self, func: Callable[..., Any], *args: Any) -> Any:
        """Run blocking pooled-connection work in a thread, after taking a db slot."""
        async with self._slot():
            return await asyncio.to_thread(func, *args)

    def _read_states(self) -> dict[str, dt.datetime]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT job_id, last_fire_at FROM schedule_state").fetchall()
        return {job_id: parse_iso(stamp) for job_id, stamp in rows}

    def _upsert_state(self, job_id: str, when: dt.datetime) -> None:
        with self.pool.connection() as conn, db.transaction(conn):
            conn.execute(
                "INSERT INTO schedule_state (job_id, last_fire_at) VALUES (?, ?) "
                "ON CONFLICT(job_id) DO UPDATE SET last_fire_at = excluded.last_fire_at",
                (job_id, iso_utc(when)),
            )
