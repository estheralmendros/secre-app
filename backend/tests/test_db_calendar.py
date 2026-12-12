"""Migration 0003_calendar.sql (specs/calendar/prd.md "Data model") and slice B core changes."""

import asyncio
import dataclasses
import sqlite3

import httpx
import pytest

from app import db
from app.agenda import store as agenda_store
from app.mail import store
from app.main import create_app
from app.rules.registry import JobContext
from tests.rules_helpers import registry_with_actions


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "x.db")
    db.migrate(c)
    yield c
    c.close()


def event(**over):
    row = {
        "calendar_id": "primary",
        "google_id": "g1",
        "start_utc": "2026-12-14T10:00:00Z",
        "end_utc": "2026-12-14T11:00:00Z",
        "synced_at": "2026-12-13T00:00:00Z",
    }
    row.update(over)
    return row


def insert(conn, table="events", **row):
    cols = ", ".join(row)
    conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


def plan(conn, sql, params=()):
    return " | ".join(r["detail"] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params))


def test_migration_applies_once(conn):
    assert db.schema_version(conn) == 3
    assert db.migrate(conn) == []
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"events", "calendar_sync_state", "calendar_notified"} <= names


def test_events_defaults(conn):
    insert(conn, **event())
    row = conn.execute("SELECT * FROM events").fetchone()
    assert (row["title"], row["location"], row["all_day"], row["transparent"]) == ("", "", 0, 0)
    assert (row["attendees"], row["organizer"], row["html_link"]) == ("[]", "", None)


def test_unique_calendar_google_id(conn):
    insert(conn, **event())
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, **event())
    insert(conn, **event(calendar_id="work"))  # same Google id in another calendar is fine


def test_unique_notified_key(conn):
    row = {"google_id": "g", "start_utc": "s", "minutes_before": 10, "notified_at": "n"}
    insert(conn, "calendar_notified", **row)
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "calendar_notified", **row)
    insert(conn, "calendar_notified", **{**row, "minutes_before": 30})


@pytest.mark.parametrize(
    "over",
    [
        {"all_day": 1},
        {"all_day": 1, "start_date": "2026-12-14"},
        {"all_day": 0, "start_date": "2026-12-14", "end_date": "2026-12-15"},
        {"all_day": 2},
        {"transparent": 2},
    ],
)
def test_checks_reject_bad_rows(conn, over):
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, **event(**over))


def test_all_day_with_dates_is_accepted(conn):
    insert(conn, **event(all_day=1, start_date="2026-12-14", end_date="2026-12-15"))


def test_sync_state_primary_key(conn):
    insert(conn, "calendar_sync_state", calendar_id="primary", last_success_at="x", event_count=1)
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "calendar_sync_state", calendar_id="primary", last_success_at="y", event_count=2)


def test_upcoming_starts_uses_the_start_index_without_a_sort(conn):
    p = plan(conn, agenda_store.UPCOMING_SQL, {"now": "a", "horizon": "b", "ids": '["primary"]'})
    assert "ix_events_start" in p
    assert "TEMP B-TREE" not in p


def test_related_emails_uses_the_received_at_index(conn):
    p = plan(conn, agenda_store.RECENT_EMAILS_SQL, {"since": "2026-12-01T00:00:00Z", "limit": 500})
    assert "ix_emails_received_at" in p


def test_emails_from_uses_the_received_at_index_without_a_sort(conn):
    p = plan(
        conn,
        agenda_store.EMAILS_FROM_SQL,
        {"addrs": '["a@x.com"]', "since": "2026-12-01T00:00:00Z", "limit": 5},
    )
    assert "ix_emails_received_at" in p
    assert "TEMP B-TREE" not in p


def test_pending_digest_keeps_the_partial_index(conn):
    p = plan(
        conn,
        "SELECT id, from_name, from_addr, subject FROM emails "
        "WHERE digest_at IS NOT NULL AND digested_at IS NULL ORDER BY +received_at, id",
    )
    assert "ix_emails_digest_pending" in p
    assert "ix_emails_received_at" not in p


def test_pending_digest_rows_orders_by_received_at_then_id(conn):
    for uid, received in (
        (1, "2026-12-11T09:00:00Z"),
        (2, "2026-12-11T08:00:00Z"),
        (3, "2026-12-11T08:00:00Z"),
    ):
        insert(
            conn,
            "emails",
            account="a",
            uidvalidity=1,
            uid=uid,
            level="normal",
            reason="default",
            received_at=received,
            ingested_at=received,
            digest_at="2026-12-11T10:00:00Z",
        )
    assert [r["id"] for r in store.pending_digest_rows(conn)] == [2, 3, 1]


# --- JobContext.services ------------------------------------------------------------------------------


def test_job_context_original_seven_arguments_still_work():
    ctx = JobContext(1, 2, 3, 4, 5, 6, None)
    assert ctx.services == {}
    ctx2 = JobContext(1, 2, 3, 4, 5, 6)
    assert ctx2.services == {} and ctx2.services is not ctx.services


def test_scheduler_job_receives_the_app_services(settings, clock):
    seen = []
    reg = registry_with_actions()

    async def probe(ctx):
        seen.append(ctx.services)

    reg.register_job("test:probe", probe, every_s=60)
    app = create_app(settings, clock, reg)
    app.state.services["x"] = object()

    async def go():
        app.state.scheduler.start(catch_up=False)
        try:
            await app.state.scheduler.fire_job("test:probe")
        finally:
            await app.state.scheduler.shutdown()

    asyncio.run(go())
    assert len(seen) == 1 and seen[0] is app.state.services


# --- calendar_transport seam ----------------------------------------------------------------------------


def test_create_app_accepts_and_stores_the_calendar_transport(settings, clock):
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    app = create_app(settings, clock, calendar_transport=transport)
    assert app.state.calendar_transport is transport
    assert create_app(dataclasses.replace(settings), clock).state.calendar_transport is None
