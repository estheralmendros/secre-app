"""SQL for the ``context_state`` table (specs/phone-signals/prd.md section 3). Writes belong inside the
caller's ``db.transaction``."""

from __future__ import annotations

import logging
import sqlite3

from app.context.state import StateRow
from app.timeutil import iso_utc, parse_iso

log = logging.getLogger(__name__)


def load_rows(conn: sqlite3.Connection) -> dict[str, StateRow]:
    rows: dict[str, StateRow] = {}
    for r in conn.execute(
        "SELECT key, value, set_at, expires_at, device_id, origin FROM context_state"
    ).fetchall():
        try:
            rows[r["key"]] = StateRow(
                r["key"],
                r["value"],
                parse_iso(r["set_at"]),
                parse_iso(r["expires_at"]) if r["expires_at"] is not None else None,
                r["device_id"],
                r["origin"],
            )
        except ValueError:
            log.warning("ignoring context_state row %r with an invalid timestamp", r["key"])
    return rows


def upsert_row(conn: sqlite3.Connection, row: StateRow) -> None:
    conn.execute(
        "INSERT INTO context_state (key, value, set_at, expires_at, device_id, origin)"
        " VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value, set_at = excluded.set_at,"
        " expires_at = excluded.expires_at, device_id = excluded.device_id, origin = excluded.origin",
        (
            row.key,
            row.value,
            iso_utc(row.set_at),
            iso_utc(row.expires_at) if row.expires_at is not None else None,
            row.device_id,
            row.origin,
        ),
    )


def delete_row(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM context_state WHERE key = ?", (key,))
