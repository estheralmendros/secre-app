"""email:prune job (specs/email-triage/prd3.md section 4)."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging

from app import builtin_jobs
from app.mail import plugin
from app.rules.registry import JobContext, default_registry
from app.timeutil import MADRID, iso_utc


def insert(conn, n, ingested_at, start=0):
    conn.executemany(
        "INSERT INTO emails(account, uidvalidity, uid, level, reason, received_at, ingested_at) "
        "VALUES ('a', 1, ?, 'normal', 'default', ?, ?)",
        [(start + i, ingested_at, ingested_at) for i in range(n)],
    )


def job_ctx(app, clock):
    return JobContext(
        now=clock().astimezone(MADRID),
        settings=app.state.settings,
        pool=app.state.pool,
        bus=app.state.bus,
        notifier=app.state.notifier,
        http=app.state.ntfy_http,
    )


def count(conn):
    return conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]


def test_job_is_registered_at_0350():
    spec = default_registry().jobs["email:prune"]
    assert spec.cron == "50 3 * * *" and spec.run is plugin.prune_job


def test_91_days_deleted_89_kept_and_sync_state_untouched(app, clock, conn, caplog):
    now = clock()
    insert(conn, 1, iso_utc(now - dt.timedelta(days=91)), 0)
    insert(conn, 1, iso_utc(now - dt.timedelta(days=89)), 1)
    conn.execute("INSERT INTO email_sync_state VALUES ('a', 'INBOX', 1, 5, '2026-01-01T00:00:00Z')")
    caplog.set_level(logging.INFO, logger="app.mail.plugin")
    asyncio.run(plugin.prune_job(job_ctx(app, clock)))
    assert count(conn) == 1
    assert conn.execute("SELECT uid FROM emails").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM email_sync_state").fetchone()[0] == 1
    assert "email prune done {'emails': 1}" in caplog.text


def test_job_deletes_12000_old_rows(app, clock, conn):
    insert(conn, 12000, iso_utc(clock() - dt.timedelta(days=200)))
    asyncio.run(plugin.prune_job(job_ctx(app, clock)))
    assert count(conn) == 0


def test_12000_old_rows_take_three_transactions(conn, clock):
    insert(conn, 12000, iso_utc(clock() - dt.timedelta(days=200)))
    statements = []
    conn.set_trace_callback(statements.append)
    cutoff = iso_utc(clock() - dt.timedelta(days=90))
    assert builtin_jobs.delete_in_batches(conn, "emails", "ingested_at < ?", (cutoff,)) == 12000
    conn.set_trace_callback(None)
    assert statements.count("BEGIN IMMEDIATE") == 3
