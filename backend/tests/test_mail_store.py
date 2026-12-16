"""Email store helpers (specs/email-triage/prd2.md section 4) against a migrated temp DB."""

import datetime as dt
import sqlite3

import pytest

from app import db
from app.mail import store
from app.mail.classifier import Classification, TriageLists
from app.mail.parse import ParsedEmail

NOW = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)
LATER = NOW + dt.timedelta(minutes=5)
NOISE = Classification("noise", "newsletter")


def parsed(message_id="<m1@x>", subject="Hola") -> ParsedEmail:
    received = dt.datetime(2026, 12, 9, 6, 30, tzinfo=dt.timezone(dt.timedelta(hours=1)))
    return ParsedEmail(message_id, "a@b.com", "Ana", subject, received, {}, "excerpt")


def insert(conn, uid=1, msg=None, cls=NOISE, account="gmail", uidvalidity=7, **kw):
    with db.transaction(conn):
        return store.insert_email(conn, account, uidvalidity, uid, msg or parsed(), cls, NOW, **kw)


def test_load_triage_lists(conn):
    with db.transaction(conn):
        conn.executemany(
            "INSERT INTO lists(name, value) VALUES (?, ?)",
            [("vip", "Boss@X.com"), ("muted", "@News.org"), ("patterns", "Factura"), ("other", "zzz")],
        )
    assert store.load_triage_lists(conn) == TriageLists.from_values(["boss@x.com"], ["news.org"], ["Factura"])


def test_load_triage_lists_empty(conn):
    assert store.load_triage_lists(conn) == TriageLists(frozenset(), frozenset(), (), ())


def test_sync_state_upsert(conn):
    assert store.get_sync_state(conn, "gmail", "INBOX") is None
    with db.transaction(conn):
        store.set_sync_state(conn, "gmail", "INBOX", 7, 10, NOW)
    assert store.get_sync_state(conn, "gmail", "INBOX") == (7, 10)
    with db.transaction(conn):
        store.set_sync_state(conn, "gmail", "INBOX", 8, 2, LATER)
    assert store.get_sync_state(conn, "gmail", "INBOX") == (8, 2)
    assert store.get_sync_state(conn, "other", "INBOX") is None
    row = conn.execute("SELECT updated_at FROM email_sync_state").fetchone()
    assert row["updated_at"] == "2026-12-09T07:05:00Z"


def test_insert_email_and_get(conn):
    new_id = insert(conn)
    assert isinstance(new_id, int)
    row = store.get_email(conn, new_id)
    assert isinstance(row, sqlite3.Row)
    assert (row["account"], row["uidvalidity"], row["uid"]) == ("gmail", 7, 1)
    assert (row["message_id"], row["from_addr"], row["from_name"], row["subject"]) == (
        "<m1@x>",
        "a@b.com",
        "Ana",
        "Hola",
    )
    assert (row["level"], row["reason"]) == ("noise", "newsletter")
    assert row["received_at"] == "2026-12-09T05:30:00Z"
    assert row["ingested_at"] == "2026-12-09T07:00:00Z"
    assert row["duplicate_of"] is None
    assert row["labels"] == "[]"


def test_insert_email_ignores_an_existing_uid(conn):
    first = insert(conn)
    assert first is not None
    assert insert(conn, msg=parsed(subject="otro")) is None
    assert conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0] == 1
    assert insert(conn, uid=2) is not None
    assert insert(conn, uidvalidity=8) is not None


def test_duplicate_of_is_stored(conn):
    first = insert(conn)
    second = insert(conn, uid=2, duplicate_of=first)
    assert store.get_email(conn, second)["duplicate_of"] == first


def test_find_by_message_id(conn):
    assert store.find_by_message_id(conn, "gmail", None) is None
    assert store.find_by_message_id(conn, "gmail", "<m1@x>") is None
    first = insert(conn)
    insert(conn, uid=2, duplicate_of=first)
    assert store.find_by_message_id(conn, "gmail", "<m1@x>") == first
    assert store.find_by_message_id(conn, "other", "<m1@x>") is None


def test_messages_without_message_id_never_match(conn):
    insert(conn, msg=parsed(message_id=None))
    assert store.find_by_message_id(conn, "gmail", None) is None


def test_get_email_missing(conn):
    assert store.get_email(conn, 999) is None


def test_insert_rejects_a_bad_level(conn):
    with pytest.raises(sqlite3.IntegrityError), db.transaction(conn):
        store.insert_email(conn, "g", 1, 1, parsed(), Classification("bogus", "default"), NOW)  # type: ignore[arg-type]


# ---- recent_for_lookup (specs/phone-signals/prd4.md section 4) -------------------------------------


def test_recent_for_lookup_window_duplicates_order_and_limit(conn):
    def put(uid, received, **kw):
        eid = insert(conn, uid=uid, msg=parsed(f"<m{uid}@x>"))
        with db.transaction(conn):
            conn.execute("UPDATE emails SET received_at=? WHERE id=?", (received, eid))
            for col, val in kw.items():
                conn.execute(f"UPDATE emails SET {col}=? WHERE id=?", (val, eid))
        return eid

    old = put(1, "2026-11-25T11:59:59Z")
    edge = put(2, "2026-11-25T12:00:00Z")
    noise = put(3, "2026-12-01T10:00:00Z")
    dup = put(4, "2026-12-02T10:00:00Z", duplicate_of=noise)
    newest = put(5, "2026-12-09T06:00:00Z", level="vip")
    same = put(6, "2026-12-09T06:00:00Z")
    since = dt.datetime(2026, 11, 25, 12, 0, tzinfo=dt.UTC)
    rows = store.recent_for_lookup(conn, since)
    assert [r["id"] for r in rows] == [same, newest, noise, edge]
    assert old not in [r["id"] for r in rows] and dup not in [r["id"] for r in rows]
    assert set(rows[0].keys()) == {"id", "from_name", "from_addr", "subject", "received_at", "level"}
    assert [r["id"] for r in store.recent_for_lookup(conn, since, limit=2)] == [same, newest]
