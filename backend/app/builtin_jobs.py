"""Built-in nightly jobs, registered through ``Registry.register_job`` (prd2 section 7)."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
import sqlite3

from app import backup, db
from app.rules.registry import JobContext, Registry
from app.timeutil import iso_utc

log = logging.getLogger(__name__)

BATCH = 5000
ORPHAN_EVENT_MIN_AGE = dt.timedelta(hours=1)  # the runner inserts an event before its runs (two commits)
BACKUP_FAILED_TITLE = "Copia de seguridad fallida"


def _delete_in_batches(conn: sqlite3.Connection, table: str, where: str, params: tuple) -> int:
    total = 0
    while True:
        with db.transaction(conn):
            cur = conn.execute(
                f"DELETE FROM {table} WHERE id IN (SELECT id FROM {table} WHERE {where} LIMIT {BATCH})",
                params,
            )
        total += cur.rowcount
        if cur.rowcount < BATCH:
            return total


def prune(conn: sqlite3.Connection, now: dt.datetime, retention_days: int) -> dict[str, int]:
    """Delete old history in batches of 5000 rows per transaction. Returns rows deleted per table."""
    cutoff = iso_utc(now - dt.timedelta(days=retention_days))
    day_ago = iso_utc(now - dt.timedelta(days=1))
    counts = {
        "rule_runs": _delete_in_batches(conn, "rule_runs", "ts < ?", (cutoff,)),
        "access_log": _delete_in_batches(conn, "access_log", "ts < ?", (cutoff,)),
        "rule_events": _delete_in_batches(
            conn,
            "rule_events",
            "ts < ? AND NOT EXISTS (SELECT 1 FROM rule_runs r WHERE r.event_id = rule_events.id)",
            (iso_utc(now - ORPHAN_EVENT_MIN_AGE),),
        ),
        "pairing_codes": _delete_in_batches(
            conn,
            "pairing_codes",
            "expires_at < ? OR (used_at IS NOT NULL AND used_at < ?)",
            (day_ago, day_ago),
        ),
    }
    return counts


def _run_prune(ctx: JobContext) -> dict[str, int]:
    with ctx.pool.connection() as conn:
        return prune(conn, ctx.now, ctx.settings.retention_days)


async def prune_job(ctx: JobContext) -> None:
    async with ctx.db_slot() if ctx.db_slot is not None else contextlib.nullcontext():
        counts = await asyncio.to_thread(_run_prune, ctx)
    log.info("prune done %s", counts)


async def backup_job(ctx: JobContext) -> None:
    try:
        path = await asyncio.to_thread(backup.run_backup, ctx.settings, ctx.now)
    except Exception as exc:
        log.error("nightly backup failed: %s", exc)
        reason = (
            exc.message_es
            if isinstance(exc, backup.BackupError)
            else f"Error inesperado ({type(exc).__name__})"
        )
        await ctx.notifier.alert(BACKUP_FAILED_TITLE, reason)
        return
    log.info("nightly backup written to %s", path)


def register(registry: Registry) -> None:
    registry.register_job("builtin:backup", backup_job, cron="30 3 * * *")
    registry.register_job("builtin:prune", prune_job, cron="45 3 * * *")
