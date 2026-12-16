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
from app.agenda.config import MAX_DAYS_AHEAD
from app.agenda.model import local_midnight
from app.agenda.slots import day_slots
from app.bus import Event
from app.relative_dates import PARTS_OF_DAY, DateParseError, DayRef, check_range, parse_day
from app.rules.actions import ActionError
from app.rules.model import RuleError
from app.rules.registry import ActionContext, JobContext, Registry
from app.timeutil import MADRID, iso_utc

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


async def _db(ctx: ActionContext, fn: Callable[[Any], T]) -> T:
    if ctx.pool is None:
        raise ActionError("database not available")

    def run() -> T:
        with ctx.pool.connection() as conn:
            return fn(conn)

    slot = ctx.db_slot() if ctx.db_slot is not None else contextlib.nullcontext()
    async with slot:
        return await asyncio.to_thread(run)


def _validator(action: str, keys: Mapping[str, Callable[[str, Any], None]]):
    """Mapping validator: only ``keys`` allowed, each checked by its own function."""

    def validate(params: Any) -> None:
        if not isinstance(params, Mapping):
            raise RuleError(f"{action} takes no parameters: use {{}}")
        for key, value in params.items():
            if key not in keys:
                raise RuleError(f"unknown {action} key '{key}'")
            keys[key](action, value)

    return validate


def _check_day(action: str, value: Any) -> None:
    if not isinstance(value, str):
        raise RuleError(f"{action} 'day' must be a string")


def _check_bypass(action: str, value: Any) -> None:
    if not isinstance(value, bool):
        raise RuleError(f"{action} 'bypass_mode' must be true or false")


def _check_min_minutes(action: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 5 <= value <= 480:
        raise RuleError(f"{action} 'min_minutes' must be an integer from 5 to 480")


def _calendar_service(ctx: ActionContext):
    service = ctx.services.get("calendar")
    if service is None or not service.enabled:
        raise ActionError("calendar disabled")
    return service


async def _resolve_day(text: str, ctx: ActionContext, *, bypass_mode: bool = False) -> DayRef:
    """parse_day + check_range against today (Madrid); on failure notify the Spanish message, then raise."""
    today = ctx.now.astimezone(MADRID).date()
    try:
        ref = parse_day(text, today)
        check_range(ref.day, today, MAX_DAYS_AHEAD)
    except DateParseError as exc:
        await ctx.notifier.notify(
            "Agenda", exc.message, "default", ["calendar"], None, rule=ctx.rule.id, bypass_mode=bypass_mode
        )
        raise ActionError(f"invalid day: {text}") from exc
    return ref


async def summary_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    service = _calendar_service(ctx)
    config = service.config
    bypass = params.get("bypass_mode") is True
    today = ctx.now.astimezone(MADRID).date()
    day = (await _resolve_day(params.get("day") or "", ctx, bypass_mode=bypass)).day
    is_today = day == today
    email = ctx.services.get("email")
    with_vip = is_today and email is not None and email.enabled

    def read(conn):
        view = store.day_view(conn, config.calendar_ids, day)
        vip = store.pending_vip(conn, ctx.now - dt.timedelta(days=VIP_DAYS)) if with_vip else None
        return view, vip

    view, vip = await _db(ctx, read)
    slots = day_slots(view, config, day, now=ctx.now if is_today else None)
    title, body = summary.format_summary(day, view, slots, config.min_free_minutes, vip, is_today=is_today)
    await ctx.notifier.notify(
        title, body, "default", ["calendar"], None, rule=ctx.rule.id, bypass_mode=bypass
    )
    return {
        "day": day.isoformat(),
        "meetings": len(view.timed),
        "all_day": len(view.all_day),
        "free_slots": None if slots is None else len(slots),
        "vip_pending": None if vip is None else vip.count,
    }


async def free_slots_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    service = _calendar_service(ctx)
    config = service.config
    today = ctx.now.astimezone(MADRID).date()
    ref = await _resolve_day(params.get("day") or "", ctx)
    minimum = params.get("min_minutes", config.min_free_minutes)
    ranges = (PARTS_OF_DAY[ref.part],) if ref.part else None
    view = await _db(ctx, lambda conn: store.day_view(conn, config.calendar_ids, ref.day))
    now = ctx.now if ref.day == today else None
    slots = day_slots(view, config, ref.day, now, minimum, ranges)
    title, body = summary.format_free_slots(ref.day, today, ref.part, slots, minimum)
    await ctx.notifier.notify(title, body, "default", ["calendar"], None, rule=ctx.rule.id)
    return {"day": ref.day.isoformat(), "part": ref.part, "free_slots": None if slots is None else len(slots)}


async def next_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    service = _calendar_service(ctx)
    config = service.config
    today = ctx.now.astimezone(MADRID).date()
    end_of_today = local_midnight(today + dt.timedelta(days=1))

    def read(conn):
        # the store horizon is inclusive: drop a meeting starting exactly at tomorrow's 00:00
        upcoming = [
            i
            for i in store.upcoming_timed(conn, config.calendar_ids, ctx.now, end_of_today)
            if i.start < end_of_today
        ]
        if not upcoming:
            return None, []
        item = upcoming[0]
        return item, store.related_for(conn, item.attendees, item.organizer, item.title, ctx.now)

    item, related = await _db(ctx, read)
    title, body = summary.format_next(item, related, ctx.now)
    await ctx.notifier.notify(title, body, "default", ["calendar"], None, rule=ctx.rule.id)
    return {
        "event_id": None if item is None else item.google_id,
        "start": None if item is None else iso_utc(item.start),
        "related": len(related),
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
    summary_keys = {"day": _check_day, "bypass_mode": _check_bypass}
    registry.register_action(
        "calendar.summary", _validator("calendar.summary", summary_keys), summary_execute, 15
    )
    free_keys = {"day": _check_day, "min_minutes": _check_min_minutes}
    registry.register_action(
        "calendar.free_slots", _validator("calendar.free_slots", free_keys), free_slots_execute, 15
    )
    registry.register_action("calendar.next", _validator("calendar.next", {}), next_execute, 15)
    registry.register_job("calendar:tick", tick_job, every_s=TICK_EVERY_S)
    registry.register_job("calendar:prune", prune_job, cron="55 3 * * *")
