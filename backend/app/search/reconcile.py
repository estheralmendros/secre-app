"""Mirror of emails and calendar events into search.db (specs/local-search/prd3.md section 3).

``read_sources`` only SELECTs from assistant.db (the caller holds one pooled connection under the main
``db_slot``) and fetches everything before returning; ``apply`` writes search.db. The two never overlap.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3

from app import db
from app.search.extract import strip_control
from app.search.store import DocRow, delete_doc, fingerprints, set_meta, upsert_doc
from app.timeutil import iso_utc

BATCH = 200
KINDS = ("email", "event")


def _fingerprint(*fields) -> str:
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _text(value):
    return strip_control(value) if isinstance(value, str) else value


def _doc(kind, source_id, title, content, meta, modified_at, meta_json) -> DocRow:
    title, content, meta = _text(title), _text(content), _text(meta)
    return DocRow(
        kind=kind,
        source_id=source_id,
        title=title,
        content=content,
        meta=meta,
        modified_at=modified_at,
        meta_json=meta_json,
        sha256=_fingerprint(title, content, meta, modified_at, meta_json),
    )


def _email(r: sqlite3.Row) -> DocRow:
    name, addr = r["from_name"], r["from_addr"]
    sender = f"{name} <{addr}>" if name and addr else (addr or name)
    meta = " ".join(part for part in (name, addr, r["account"]) if part)
    meta_json = {
        "email_id": r["id"],
        "account": r["account"],
        "sender": sender,
        "received_at": r["received_at"],
    }
    return _doc("email", str(r["id"]), r["subject"], "", meta, r["received_at"], meta_json)


def _attendees(raw: str) -> list[str]:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [str(x) for x in value] if isinstance(value, list) else []


def _event(r: sqlite3.Row) -> DocRow:
    meta = " ".join([*_attendees(r["attendees"]), r["organizer"] or ""]).strip()
    meta_json = {
        "calendar_id": r["calendar_id"],
        "start": r["start_utc"],
        "end": r["end_utc"],
        "all_day": bool(r["all_day"]),
        "start_date": r["start_date"],
        "location": r["location"],
        "html_link": r["html_link"],
    }
    source_id = f"{r['calendar_id']}/{r['google_id']}"
    return _doc("event", source_id, r["title"], r["location"], meta, r["start_utc"], meta_json)


def read_sources(main_conn: sqlite3.Connection) -> tuple[list[DocRow], list[DocRow]]:
    """Emails (``duplicate_of IS NULL``) and events as DocRows, fingerprint in ``DocRow.sha256``."""
    emails = main_conn.execute(
        "SELECT id, subject, from_name, from_addr, account, received_at FROM emails"
        " WHERE duplicate_of IS NULL"
    ).fetchall()
    events = main_conn.execute(
        "SELECT calendar_id, google_id, title, location, attendees, organizer, start_utc, end_utc, all_day,"
        " start_date, html_link FROM events"
    ).fetchall()
    return [_email(r) for r in emails], [_event(r) for r in events]


def apply(search_conn: sqlite3.Connection, kind: str, rows: list[DocRow], now: dt.datetime) -> dict[str, int]:
    """Upsert new or changed rows and delete the missing ones, 200 operations per transaction."""
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}")
    known = fingerprints(search_conn, kind)
    wanted = {row.source_id for row in rows}
    changed = [row for row in rows if known.get(row.source_id) != row.sha256]
    missing = [sid for sid in known if sid not in wanted]
    for i in range(0, len(changed), BATCH):
        with db.transaction(search_conn):
            for row in changed[i : i + BATCH]:
                upsert_doc(search_conn, row, now)
    for i in range(0, len(missing), BATCH):
        with db.transaction(search_conn):
            for sid in missing[i : i + BATCH]:
                delete_doc(search_conn, kind, sid)
    return {"upserted": len(changed), "deleted": len(missing)}


def mark_reconciled(search_conn: sqlite3.Connection, now: dt.datetime) -> None:
    """``meta.last_reconcile_at`` (the service calls it at the end of a reconcile)."""
    with db.transaction(search_conn):
        set_meta(search_conn, "last_reconcile_at", iso_utc(now))
