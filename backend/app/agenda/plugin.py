"""Calendar feature plugin: the ``calendar:tick`` and ``calendar:prune`` jobs."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

from app import builtin_jobs
from app.agenda import store, summary
from app.agenda.slots import day_slots
from app.bus import Event
from app.rules.actions import ActionError
from app.rules.model import RuleError
from app.rules.registry import ActionContext, JobContext, Registry
from app.timeutil import iso_utc

log = logging.getLogger(__name__)

T = TypeVar("T")

TICK_EVERY_S = 60
MINUTES_BEFORE_DEFAULT = 10
MINUTES_BEFORE_MAX = 120
VIP_DAYS = 2


def validate_starting(params: Mapping[str, Any]) -> Mapping[str, Any]:
    """{} -> {"minutes_before": 10}; unknown keys and out-of-range values raise RuleError."""
    for key in params:
        if key != "minutes_before":
            raise RuleError(f"unknown calendar.event_starting key '{key}'")
    minutes = params.get("minutes_before", MINUTES_BEFORE_DEFAULT)
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= MINUTES_BEFORE_MAX:
        raise RuleError(f"minutes_before must be an integer from 1 to {MINUTES_BEFORE_MAX}")
    return {"minutes_before": minutes}


def match_starting(event: Event, params: Mapping[str, Any], rule_id: str) -> bool:
    return (
        event.type == "calendar.event_starting"
        and event.device_id is None
        and event.data.get("minutes_before") == params["minutes_before"]
    )


def _empty_validator(action: str):
    def validate(params: Any) -> None:
        if not isinstance(params, Mapping):
            raise RuleError(f"{action} takes no parameters: use {{}}")
        for key in params:
            raise RuleError(f"unknown {action} key '{key}'")

    return validate


async def _db(ctx: ActionContext, fn: Callable[[Any], T]) -> T:
    if ctx.pool is None:
        raise ActionError("database not available")

    def run() -> T:
        with ctx.pool.connection() as conn:
            return fn(conn)

    slot = ctx.db_slot() if ctx.db_slot is not None else contextlib.nullcontext()
    async with slot:
        return await asyncio.to_thread(run)


async def summary_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    service = ctx.services.get("calendar")
    if service is None or not service.enabled:
        raise ActionError("calendar disabled")
    config = service.config
    day = ctx.now.date()
    email = ctx.services.get("email")
    with_vip = email is not None and email.enabled

    def read(conn):
        view = store.day_view(conn, config.calendar_ids, day)
        vip = store.pending_vip(conn, ctx.now - dt.timedelta(days=VIP_DAYS)) if with_vip else None
        return view, vip

    view, vip = await _db(ctx, read)
    slots = day_slots(view, config, day, now=ctx.now)
    title, body = summary.format_summary(day, view, slots, config.min_free_minutes, vip)
    await ctx.notifier.notify(title, body, "default", ["calendar"], None, rule=ctx.rule.id)
    return {
        "meetings": len(view.timed),
        "all_day": len(view.all_day),
        "free_slots": None if slots is None else len(slots),
        "vip_pending": None if vip is None else vip.count,
    }


async def tick_job(ctx: JobContext) -> None:
    service = ctx.services.get("calendar")
    if service is None or not service.enabled:
        return
    await service.tick(ctx.now)


def _prune(ctx: JobContext) -> dict[str, int]:
    cutoff = iso_utc(ctx.now - dt.timedelta(days=ctx.settings.retention_days))
    with ctx.pool.connection() as conn:
        return {
            "events": builtin_jobs.delete_in_batches(conn, "events", "end_utc < ?", (cutoff,)),
            "calendar_notified": builtin_jobs.delete_in_batches(
                conn, "calendar_notified", "notified_at < ?", (cutoff,)
            ),
        }


async def prune_job(ctx: JobContext) -> None:
    async with ctx.db_slot() if ctx.db_slot is not None else contextlib.nullcontext():
        deleted = await asyncio.to_thread(_prune, ctx)
    log.info("calendar prune done %s", deleted)


def register(registry: Registry) -> None:
    registry.register_trigger("calendar.event_starting", validate_starting, match_starting)
    registry.register_action("calendar.summary", _empty_validator("calendar.summary"), summary_execute, 15)
    registry.register_job("calendar:tick", tick_job, every_s=TICK_EVERY_S)
    registry.register_job("calendar:prune", prune_job, cron="55 3 * * *")
