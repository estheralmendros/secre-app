"""Email persistence helpers (specs/email-triage/prd2.md section 4).

Sync functions on a ``sqlite3.Connection``: callers wrap writes in ``db.transaction(conn)`` and run them in
``asyncio.to_thread`` under ``db_slot``."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3

from app.mail.classifier import Classification, TriageLists
from app.mail.parse import ParsedEmail
from app.timeutil import iso_utc


def load_triage_lists(conn: sqlite3.Connection) -> TriageLists:
    values: dict[str, list[str]] = {"vip": [], "muted": [], "patterns": []}
    for row in conn.execute("SELECT name, value FROM lists WHERE name IN ('vip', 'muted', 'patterns')"):
        values[row["name"]].append(row["value"])
    return TriageLists.from_values(values["vip"], values["muted"], values["patterns"])


def vip_muted_values(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Raw ``vip`` / ``muted`` list values, sorted, for per-email matching."""
    values: dict[str, list[str]] = {"vip": [], "muted": []}
    for row in conn.execute("SELECT name, value FROM lists WHERE name IN ('vip', 'muted') ORDER BY value"):
        values[row["name"]].append(row["value"])
    return values


def get_sync_state(conn: sqlite3.Connection, account: str, folder: str) -> tuple[int, int] | None:
    """``(uidvalidity, last_uid)`` or None."""
    row = conn.execute(
        "SELECT uidvalidity, last_uid FROM email_sync_state WHERE account = ? AND folder = ?",
        (account, folder),
    ).fetchone()
    return (row["uidvalidity"], row["last_uid"]) if row else None


def set_sync_state(
    conn: sqlite3.Connection, account: str, folder: str, uidvalidity: int, last_uid: int, now: dt.datetime
) -> None:
    conn.execute(
        "INSERT INTO email_sync_state(account, folder, uidvalidity, last_uid, updated_at) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(account, folder) DO UPDATE SET "
        "uidvalidity = excluded.uidvalidity, last_uid = excluded.last_uid, updated_at = excluded.updated_at",
        (account, folder, uidvalidity, last_uid, iso_utc(now)),
    )


def insert_email(
    conn: sqlite3.Connection,
    account: str,
    uidvalidity: int,
    uid: int,
    msg: ParsedEmail,
    cls: Classification,
    now: dt.datetime,
    duplicate_of: int | None = None,
) -> int | None:
    """``ON CONFLICT ... DO NOTHING`` (not ``OR IGNORE``, which would also swallow CHECK failures).

    New row id, or None when ``(account, uidvalidity, uid)`` already exists."""
    cur = conn.execute(
        "INSERT INTO emails(account, uidvalidity, uid, message_id, from_addr, from_name, subject, "
        "level, reason, received_at, ingested_at, duplicate_of) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(account, uidvalidity, uid) DO NOTHING",
        (
            account,
            uidvalidity,
            uid,
            msg.message_id,
            msg.from_addr,
            msg.from_name,
            msg.subject,
            cls.level,
            cls.reason,
            iso_utc(msg.received_at),
            iso_utc(now),
            duplicate_of,
        ),
    )
    return cur.lastrowid if cur.rowcount else None


def find_by_message_id(conn: sqlite3.Connection, account: str, message_id: str | None) -> int | None:
    """The earliest row id with this Message-ID in the account (None for a missing Message-ID)."""
    if message_id is None:
        return None
    row = conn.execute(
        "SELECT MIN(id) AS id FROM emails WHERE account = ? AND message_id = ?", (account, message_id)
    ).fetchone()
    return row["id"]


def get_email(conn: sqlite3.Connection, email_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM emails WHERE id = ?", (email_id,)).fetchone()


# ---- digest, archived summary, prune (prd3 sections 2-4) ------------------------------------------

_MARK_CHUNK = 500  # well below SQLite's variable limit


def queue_digest(conn: sqlite3.Connection, email_id: int, now: dt.datetime) -> bool:
    """Queue the mail for the next digest; False when it was already queued (``digest_at`` is kept)."""
    cur = conn.execute(
        "UPDATE emails SET digest_at = ? WHERE id = ? AND digest_at IS NULL", (iso_utc(now), email_id)
    )
    return cur.rowcount == 1


def pending_digest_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, from_name, from_addr, subject FROM emails "
        "WHERE digest_at IS NOT NULL AND digested_at IS NULL ORDER BY +received_at, id"
    ).fetchall()


def mark_digested(conn: sqlite3.Connection, ids: list[int], now: dt.datetime) -> None:
    for i in range(0, len(ids), _MARK_CHUNK):
        chunk = ids[i : i + _MARK_CHUNK]
        conn.execute(
            f"UPDATE emails SET digested_at = ? WHERE id IN ({','.join('?' * len(chunk))})",
            (iso_utc(now), *chunk),
        )


def archived_since_rows(conn: sqlite3.Connection, since: dt.datetime) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, from_name, from_addr, subject FROM emails WHERE archived_at >= ? "
        "ORDER BY archived_at, id",
        (iso_utc(since),),
    ).fetchall()


def add_label_to_row(conn: sqlite3.Connection, email_id: int, label: str) -> list[str]:
    """Append ``label`` to the row's JSON ``labels`` once; returns the new list."""
    row = conn.execute("SELECT labels FROM emails WHERE id = ?", (email_id,)).fetchone()
    labels = json.loads(row["labels"]) if row else []
    if label not in labels:
        labels.append(label)
        conn.execute("UPDATE emails SET labels = ? WHERE id = ?", (json.dumps(labels), email_id))
    return labels


def mark_archived(conn: sqlite3.Connection, email_id: int, now: dt.datetime, folder: str | None) -> None:
    """Row left INBOX: ``archived_at`` (and ``folder`` when the mail moved to one)."""
    if folder is None:
        conn.execute("UPDATE emails SET archived_at = ? WHERE id = ?", (iso_utc(now), email_id))
    else:
        conn.execute(
            "UPDATE emails SET archived_at = ?, folder = ? WHERE id = ?", (iso_utc(now), folder, email_id)
        )


def inbox_page(
    conn: sqlite3.Connection, level: str | None, account: str | None, limit: int, before_id: int | None
) -> tuple[list[dict], int | None]:
    """Newest first, keyset-paginated by id: ``(items, next_before_id)`` (``limit + 1`` rows are fetched)."""
    where, args = [], []
    for column, value in (("level", level), ("account", account)):
        if value is not None:
            where.append(f"{column} = ?")
            args.append(value)
    if before_id is not None:
        where.append("id < ?")
        args.append(before_id)
    sql = (
        "SELECT id, account, from_addr, from_name, subject, level, reason, received_at, labels, folder, "
        "archived_at, digest_at, digested_at FROM emails"
        + (" WHERE " + " AND ".join(where) if where else "")
        + " ORDER BY id DESC LIMIT ?"
    )
    rows = conn.execute(sql, (*args, limit + 1)).fetchall()
    more = len(rows) > limit
    items = [{**dict(r), "labels": json.loads(r["labels"])} for r in rows[:limit]]
    return items, items[-1]["id"] if more else None


def level_counts(conn: sqlite3.Connection, account: str | None = None) -> dict[str, int]:
    """Rows per level over the whole ``emails`` table (or one account); missing levels are 0."""
    counts = {"vip": 0, "normal": 0, "noise": 0}
    sql = "SELECT level, COUNT(*) FROM emails" + (" WHERE account = ?" if account is not None else "")
    for level, n in conn.execute(sql + " GROUP BY level", (account,) if account is not None else ()):
        counts[level] = n
    return counts


def email_detail(conn: sqlite3.Connection, email_id: int) -> dict | None:
    """One email's inbox fields plus ``ingested_at`` and ``duplicate_of``; ``None`` when unknown."""
    row = conn.execute(
        "SELECT id, account, from_addr, from_name, subject, level, reason, received_at, ingested_at, labels, "
        "folder, archived_at, digest_at, digested_at, duplicate_of FROM emails WHERE id = ?",
        (email_id,),
    ).fetchone()
    return None if row is None else {**dict(row), "labels": json.loads(row["labels"])}


SENDER_CANDIDATES_MAX = 2000


def recent_for_lookup(
    conn: sqlite3.Connection, since: dt.datetime, limit: int = SENDER_CANDIDATES_MAX
) -> list[sqlite3.Row]:
    """Newest-first header fields of recent, non-duplicate mail of every level (sender lookup)."""
    return conn.execute(
        "SELECT id, from_name, from_addr, subject, received_at, level FROM emails "
        "WHERE received_at >= ? AND duplicate_of IS NULL ORDER BY received_at DESC, id DESC LIMIT ?",
        (iso_utc(since), limit),
    ).fetchall()
