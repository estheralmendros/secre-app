"""Migration 0004_context.sql (specs/phone-signals/prd.md section 3)."""

import sqlite3

import pytest

from app import db


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "x.db")
    db.migrate(c)
    yield c
    c.close()


def row(key="location", **over):
    r = {"key": key, "value": "casa", "set_at": "2026-12-14T08:00:00Z", "origin": "api"}
    r.update(over)
    return r


def insert(conn, **r):
    conn.execute(
        f"INSERT INTO context_state ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", tuple(r.values())
    )


def test_migration_applies_once(conn):
    assert db.schema_version(conn) == 4
    assert db.migrate(conn) == []
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "context_state" in names


@pytest.mark.parametrize("key", ["location", "network", "mode_auto", "mode_manual"])
def test_allowed_keys(conn, key):
    insert(conn, **row(key))


def test_key_check_rejects_other_keys(conn):
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, **row("mode"))


def test_nullable_value_and_required_columns(conn):
    insert(conn, **row(value=None))
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, **row("network", origin=None))


def test_upsert_on_conflict_do_update(conn):
    sql = (
        "INSERT INTO context_state(key, value, set_at, origin) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, set_at = excluded.set_at"
    )
    conn.execute(sql, ("location", "casa", "2026-12-14T08:00:00Z", "api"))
    conn.execute(sql, ("location", "oficina", "2026-12-14T09:00:00Z", "api"))
    rows = conn.execute("SELECT value FROM context_state").fetchall()
    assert [r[0] for r in rows] == ["oficina"]
