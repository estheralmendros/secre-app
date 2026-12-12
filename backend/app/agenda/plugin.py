"""Calendar feature plugin: the ``calendar:tick`` and ``calendar:prune`` jobs."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging

from app import builtin_jobs
from app.rules.registry import JobContext, Registry
from app.timeutil import iso_utc

log = logging.getLogger(__name__)

TICK_EVERY_S = 60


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
    registry.register_job("calendar:tick", tick_job, every_s=TICK_EVERY_S)
    registry.register_job("calendar:prune", prune_job, cron="55 3 * * *")
