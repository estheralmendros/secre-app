"""Sync store helpers (specs/calendar/prd2.md section 4). Sync sqlite3; callers own the transaction."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections.abc import Sequence

from app.agenda.model import CalendarEvent
from app.timeutil import iso_utc

_UPSERT = """
INSERT INTO events (calendar_id, google_id, title, location, start_utc, end_utc, all_day, start_date,
                    end_date, transparent, attendees, organizer, html_link, synced_at)
VALUES (:calendar_id, :google_id, :title, :location, :start_utc, :end_utc, :all_day, :start_date,
        :end_date, :transparent, :attendees, :organizer, :html_link, :now)
ON CONFLICT(calendar_id, google_id) DO UPDATE SET
  title = excluded.title, location = excluded.location, start_utc = excluded.start_utc,
  end_utc = excluded.end_utc, all_day = excluded.all_day, start_date = excluded.start_date,
  end_date = excluded.end_date, transparent = excluded.transparent, attendees = excluded.attendees,
  organizer = excluded.organizer, html_link = excluded.html_link, synced_at = excluded.synced_at
"""


def _row(e: CalendarEvent, now: str) -> dict:
    return {
        "calendar_id": e.calendar_id,
        "google_id": e.google_id,
        "title": e.title,
        "location": e.location,
        "start_utc": iso_utc(e.start),
        "end_utc": iso_utc(e.end),
        "all_day": int(e.all_day),
        "start_date": e.start_date.isoformat() if e.start_date else None,
        "end_date": e.end_date.isoformat() if e.end_date else None,
        "transparent": int(e.transparent),
        "attendees": json.dumps(list(e.attendees)),
        "organizer": e.organizer,
        "html_link": e.html_link,
        "now": now,
    }


def replace_window(
    conn: sqlite3.Connection,
    calendar_id: str,
    events: Sequence[CalendarEvent],
    window_start: dt.datetime,
    window_end: dt.datetime,
    now: dt.datetime,
) -> int:
    """Upsert every event, delete this calendar's other rows overlapping the window, record the sync.

    Must run inside ``db.transaction``."""
    now_s = iso_utc(now)
    conn.executemany(_UPSERT, [_row(e, now_s) for e in events])
    conn.execute(
        "DELETE FROM events WHERE calendar_id = ? AND start_utc < ? AND end_utc > ? "
        "AND google_id NOT IN (SELECT value FROM json_each(?))",
        (
            calendar_id,
            iso_utc(window_end),
            iso_utc(window_start),
            json.dumps([e.google_id for e in events]),
        ),
    )
    conn.execute(
        "INSERT INTO calendar_sync_state (calendar_id, last_success_at, event_count) VALUES (?, ?, ?) "
        "ON CONFLICT(calendar_id) DO UPDATE SET last_success_at = excluded.last_success_at, "
        "event_count = excluded.event_count",
        (calendar_id, now_s, len(events)),
    )
    return len(events)


def sync_states(conn: sqlite3.Connection) -> dict[str, tuple[str, int]]:
    rows = conn.execute("SELECT calendar_id, last_success_at, event_count FROM calendar_sync_state")
    return {r[0]: (r[1], r[2]) for r in rows.fetchall()}
