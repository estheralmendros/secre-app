"""Migration 0002_email.sql (specs/email-triage/prd.md "Data model")."""

import datetime as dt
import sqlite3

import pytest

from app import db
from app.mail import store


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "x.db")
    db.migrate(c)
    yield c
    c.close()


def insert(conn, **over):
    row = {
        "account": "personal",
        "uidvalidity": 1,
        "uid": 1,
        "level": "normal",
        "reason": "default",
        "received_at": "2026-12-11T08:00:00Z",
        "ingested_at": "2026-12-11T08:00:01Z",
    }
    row.update(over)
    cols = ", ".join(row)
    conn.execute(f"INSERT INTO emails ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


def test_migration_applies_once_and_there_is_no_events_table(conn):
    assert db.schema_version(conn) == 2
    assert db.migrate(conn) == []
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"emails", "email_sync_state"} <= names
    assert "events" not in names


def test_defaults(conn):
    insert(conn)
    row = conn.execute("SELECT * FROM emails").fetchone()
    assert (row["from_addr"], row["from_name"], row["subject"], row["labels"]) == ("", "", "", "[]")
    assert row["message_id"] is None and row["digest_at"] is None and row["duplicate_of"] is None


def test_unique_account_uidvalidity_uid(conn):
    insert(conn)
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn)
    insert(conn, uid=2)
    insert(conn, uidvalidity=2)
    insert(conn, account="other")


@pytest.mark.parametrize("over", [{"level": "urgent"}, {"reason": "other"}])
def test_check_constraints(conn, over):
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, **over)


def test_sync_state_primary_key(conn):
    sql = "INSERT INTO email_sync_state VALUES ('a','INBOX',1,5,'2026-12-11T08:00:00Z')"
    conn.execute(sql)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql)


def _plan(conn, sql, params=()):
    return " ".join(r["detail"] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params))


def _captured(conn, call):
    """The SELECT statements ``call(conn)`` really runs (trace callback, parameters expanded)."""
    seen = []
    conn.set_trace_callback(seen.append)
    try:
        call(conn)
    finally:
        conn.set_trace_callback(None)
    return [sql for sql in seen if sql.lstrip().upper().startswith("SELECT")]


def _plans(conn, call):
    statements = _captured(conn, call)
    assert statements, "the store function ran no SELECT"
    return [" ".join(r["detail"] for r in conn.execute("EXPLAIN QUERY PLAN " + sql)) for sql in statements]


NOW = dt.datetime(2026, 12, 11, 9, 0, tzinfo=dt.UTC)


def test_inbox_by_level_uses_the_level_index(conn):
    (plan,) = _plans(conn, lambda c: store.inbox_page(c, "vip", None, 20, None))
    assert "ix_emails_level_id" in plan
    assert "TEMP B-TREE" not in plan


def test_inbox_by_account_uses_the_account_index(conn):
    (plan,) = _plans(conn, lambda c: store.inbox_page(c, None, "a", 20, None))
    assert "ix_emails_account_id" in plan
    assert "TEMP B-TREE" not in plan


def test_inbox_with_level_account_and_before_id_uses_an_index_without_sorting(conn):
    (plan,) = _plans(conn, lambda c: store.inbox_page(c, "vip", "a", 20, 500))
    assert "USING INDEX ix_emails_" in plan or "USING COVERING INDEX ix_emails_" in plan
    assert "TEMP B-TREE" not in plan


def test_pending_digest_uses_the_partial_index(conn):
    (plan,) = _plans(conn, store.pending_digest_rows)
    assert "ix_emails_digest_pending" in plan


def test_archived_since_uses_the_archived_index(conn):
    (plan,) = _plans(conn, lambda c: store.archived_since_rows(c, NOW))
    assert "ix_emails_archived_at" in plan


def test_prune_uses_the_ingested_at_index(conn):
    plan = _plan(conn, "SELECT id FROM emails WHERE ingested_at < ?", ("x",))
    assert "ix_emails_ingested_at" in plan
