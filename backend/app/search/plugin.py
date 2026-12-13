"""Search feature plugin (specs/local-search/prd3.md section 6): the reconcile, queue and night jobs."""

from __future__ import annotations

import logging

from app.rules.registry import JobContext, Registry

log = logging.getLogger(__name__)

RECONCILE_EVERY_S = 300
QUEUE_EVERY_S = 60


def _service(ctx: JobContext):
    service = ctx.services.get("search")
    return service if service is not None and service.enabled else None


async def reconcile_job(ctx: JobContext) -> None:
    service = _service(ctx)
    if service is None:
        return
    result = await service.reconcile(ctx.pool, ctx.db_slot, ctx.now)
    summary = {kind: result[kind] for kind in ("email", "event") if kind in result}
    changed = any(stats["upserted"] or stats["deleted"] for stats in summary.values())
    log.log(logging.INFO if changed else logging.DEBUG, "search reconcile done %s", summary)
    await service.refresh_watcher()  # a disk mounted later is picked up within one period


async def queue_job(ctx: JobContext) -> None:
    service = _service(ctx)
    if service is not None:
        await service.drain(ctx.now)


async def night_job(ctx: JobContext) -> None:
    service = _service(ctx)
    if service is not None:
        await service.night(ctx.now)


def register(registry: Registry) -> None:
    registry.register_job("search:reconcile", reconcile_job, every_s=RECONCILE_EVERY_S)
    registry.register_job("search:queue", queue_job, every_s=QUEUE_EVERY_S)
    # prd4 adds: registry.register_action("search.run", ...)


def register_night_job(registry: Registry, cron: str) -> None:
    """Called by create_app with the configured ``night_cron`` (DEFAULT_NIGHT_CRON when documents are off);
    skipped when the registry already has ``search:night`` (custom test registries)."""
    if "search:night" in registry.jobs:
        return
    registry.register_job("search:night", night_job, cron=cron, catch_up=False)
