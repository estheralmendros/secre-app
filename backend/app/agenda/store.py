"""Sync store helpers (specs/calendar/prd2.md section 4). Sync sqlite3; callers own the transaction."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.agenda.model import CalendarEvent, local_midnight
from app.agenda.related import (
    CANDIDATES_MAX,
    RELATED_DAYS,
    RELATED_MAX,
    EmailCandidate,
    rank_related,
    title_words,
)
from app.agenda.summary import VIP_MAX, VipPending
from app.timeutil import MADRID, iso_utc, parse_iso

_UPSERT = """
INSERT INTO events (calendar_id, google_id, title, location, start_utc, end_utc, all_day, start_date,
                    end_date, transparent, attendees, organizer, html_link, synced_at)
VALUES (:calendar_id, :google_id, :title, :location, :start_utc, :end_utc, :all_day, :start_date,
        :end_date, :transparent, :attendees, :organizer, :html_link, :now)
ON CONFLICT(calendar_id, google_id) DO UPDATE SET
  title = excluded.title, location = excluded.location, start_utc = excluded.start_utc,
  end_utc = excluded.end_utc, all_day = excluded.all_day, start_date = excluded.start_date,
  end_date = excluded.end_date, transparent = excluded.transparent, attendees = excluded.attendees,
  organizer = excluded.organizer, html_link = excluded.html_link
WHERE title IS NOT excluded.title OR location IS NOT excluded.location
   OR start_utc IS NOT excluded.start_utc OR end_utc IS NOT excluded.end_utc
   OR all_day IS NOT excluded.all_day OR start_date IS NOT excluded.start_date
   OR end_date IS NOT excluded.end_date OR transparent IS NOT excluded.transparent
   OR attendees IS NOT excluded.attendees OR organizer IS NOT excluded.organizer
   OR html_link IS NOT excluded.html_link
"""


def _row(e: CalendarEvent, now: str) -> dict[str, Any]:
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
) -> bool:
    """Upsert every event, delete this calendar's other rows overlapping the window, record the sync.

    Returns True when event content changed (row inserted, updated or deleted); a re-sync of identical
    events only refreshes ``synced_at``. Must run inside ``db.transaction``."""
    now_s = iso_utc(now)
    ids = json.dumps([e.google_id for e in events])
    changed = conn.executemany(_UPSERT, [_row(e, now_s) for e in events]).rowcount > 0
    conn.execute(
        "UPDATE events SET synced_at = ? WHERE calendar_id = ? AND synced_at IS NOT ? "
        "AND google_id IN (SELECT value FROM json_each(?))",
        (now_s, calendar_id, now_s, ids),
    )
    deleted = conn.execute(
        "DELETE FROM events WHERE calendar_id = ? AND start_utc < ? AND end_utc > ? "
        "AND google_id NOT IN (SELECT value FROM json_each(?))",
        (
            calendar_id,
            iso_utc(window_end),
            iso_utc(window_start),
            ids,
        ),
    ).rowcount
    conn.execute(
        "INSERT INTO calendar_sync_state (calendar_id, last_success_at, event_count) VALUES (?, ?, ?) "
        "ON CONFLICT(calendar_id) DO UPDATE SET last_success_at = excluded.last_success_at, "
        "event_count = excluded.event_count",
        (calendar_id, now_s, len(events)),
    )
    return changed or deleted > 0


def sync_states(conn: sqlite3.Connection) -> dict[str, tuple[str, int]]:
    rows = conn.execute("SELECT calendar_id, last_success_at, event_count FROM calendar_sync_state")
    return {r[0]: (r[1], r[2]) for r in rows.fetchall()}


# ---- prd3: day view, related emails, upcoming starts, dedupe, pending VIP ----------------------------


@dataclass(frozen=True)
class DayItem:
    google_id: str
    calendar_id: str
    title: str
    location: str
    start: dt.datetime  # aware UTC
    end: dt.datetime
    all_day: bool
    start_date: dt.date | None
    end_date: dt.date | None  # exclusive
    transparent: bool
    attendees: tuple[str, ...]
    organizer: str
    html_link: str | None


@dataclass(frozen=True)
class DayView:
    timed: tuple[DayItem, ...]  # ordered by start, then title
    all_day: tuple[DayItem, ...]  # ordered by start_date, then title


_ITEM_COLS = (
    "calendar_id, google_id, title, location, start_utc, end_utc, all_day, start_date, end_date, "
    "transparent, attendees, organizer, html_link"
)


def _item(r: sqlite3.Row | tuple) -> DayItem:
    return DayItem(
        google_id=r[1],
        calendar_id=r[0],
        title=r[2],
        location=r[3],
        start=parse_iso(r[4]),
        end=parse_iso(r[5]),
        all_day=bool(r[6]),
        start_date=dt.date.fromisoformat(r[7]) if r[7] else None,
        end_date=dt.date.fromisoformat(r[8]) if r[8] else None,
        transparent=bool(r[9]),
        attendees=tuple(json.loads(r[10])),
        organizer=r[11],
        html_link=r[12],
    )


def _best_by_google_id(items: Sequence[DayItem], calendar_ids: Sequence[str]) -> dict[str, DayItem]:
    """One pass: per google_id, the row from the first calendar in config order."""
    order = {c: i for i, c in enumerate(calendar_ids)}
    best: dict[str, DayItem] = {}
    for it in items:
        cur = best.get(it.google_id)
        if cur is None or order.get(it.calendar_id, 1 << 30) < order.get(cur.calendar_id, 1 << 30):
            best[it.google_id] = it
    return best


def _first_calendar(items: Sequence[DayItem], calendar_ids: Sequence[str]) -> list[DayItem]:
    """Keep one row per google_id: the one from the first calendar in config order."""
    return list(_best_by_google_id(items, calendar_ids).values())


def day_view(conn: sqlite3.Connection, calendar_ids: Sequence[str], day: dt.date) -> DayView:
    lo, hi = local_midnight(day), local_midnight(day + dt.timedelta(days=1))
    rows = conn.execute(
        f"SELECT {_ITEM_COLS} FROM events WHERE start_utc < :hi "
        "AND (end_utc > :lo OR (end_utc = start_utc AND start_utc >= :lo)) "
        "AND calendar_id IN (SELECT value FROM json_each(:ids))",
        {"lo": iso_utc(lo), "hi": iso_utc(hi), "ids": json.dumps(list(calendar_ids))},
    ).fetchall()
    items = _first_calendar([_item(r) for r in rows], calendar_ids)
    timed = sorted((i for i in items if not i.all_day), key=lambda i: (i.start, i.title))
    all_day = sorted((i for i in items if i.all_day), key=lambda i: (i.start_date, i.title))
    return DayView(timed=tuple(timed), all_day=tuple(all_day))


UPCOMING_SQL = (
    f"SELECT {_ITEM_COLS} FROM events WHERE all_day = 0 AND transparent = 0 AND start_utc > :now "
    "AND start_utc <= :horizon "
    "AND +calendar_id IN (SELECT value FROM json_each(:ids)) ORDER BY start_utc, id"
)


def upcoming_timed(
    conn: sqlite3.Connection, calendar_ids: Sequence[str], now: dt.datetime, horizon: dt.datetime
) -> list[DayItem]:
    """Timed, non-transparent events starting in (now, horizon], by start; one row per google_id."""
    rows = conn.execute(
        UPCOMING_SQL,
        {"now": iso_utc(now), "horizon": iso_utc(horizon), "ids": json.dumps(list(calendar_ids))},
    ).fetchall()
    return _first_calendar_ordered([_item(r) for r in rows], calendar_ids)


def next_meeting(
    conn: sqlite3.Connection, calendar_ids: Sequence[str], now: dt.datetime
) -> tuple[DayItem | None, list[EmailCandidate]]:
    """The first timed, non-transparent event starting strictly after ``now`` and before the next Madrid
    midnight (one in progress is not "next"), with its related emails. Shared by ``calendar.next`` and
    ``GET /api/v1/calendar/next``."""
    end_of_today = local_midnight(now.astimezone(MADRID).date() + dt.timedelta(days=1))
    # the horizon of upcoming_timed is inclusive: drop a meeting starting exactly at tomorrow's 00:00
    upcoming = [i for i in upcoming_timed(conn, calendar_ids, now, end_of_today) if i.start < end_of_today]
    if not upcoming:
        return None, []
    item = upcoming[0]
    return item, related_for(conn, item.attendees, item.organizer, item.title, now)


def _first_calendar_ordered(items: list[DayItem], calendar_ids: Sequence[str]) -> list[DayItem]:
    best = _best_by_google_id(items, calendar_ids)
    return [i for i in items if best[i.google_id] is i]


def mark_notified(
    conn: sqlite3.Connection, google_id: str, start_utc: dt.datetime, minutes_before: int, now: dt.datetime
) -> bool:
    """INSERT OR IGNORE the dedupe row; True when newly marked. Must run inside ``db.transaction``."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO calendar_notified (google_id, start_utc, minutes_before, notified_at) "
        "VALUES (?, ?, ?, ?)",
        (google_id, iso_utc(start_utc), minutes_before, iso_utc(now)),
    )
    return cur.rowcount == 1


def unmark_notified(
    conn: sqlite3.Connection, google_id: str, start_utc: dt.datetime, minutes_before: int
) -> None:
    """Remove the dedupe row (publish failed). Must run inside ``db.transaction``."""
    conn.execute(
        "DELETE FROM calendar_notified WHERE google_id = ? AND start_utc = ? AND minutes_before = ?",
        (google_id, iso_utc(start_utc), minutes_before),
    )


_EMAIL_COLS = "id, from_name, from_addr, subject, received_at"
_EMAIL_FILTER = "received_at >= :since AND level != 'noise' AND duplicate_of IS NULL"
EMAILS_FROM_SQL = (
    f"SELECT {_EMAIL_COLS} FROM emails WHERE from_addr IN (SELECT value FROM json_each(:addrs)) "
    f"AND {_EMAIL_FILTER} ORDER BY received_at DESC, id DESC LIMIT :limit"
)
RECENT_EMAILS_SQL = (
    f"SELECT {_EMAIL_COLS} FROM emails WHERE {_EMAIL_FILTER} ORDER BY received_at DESC, id DESC LIMIT :limit"
)


def _candidates(rows) -> list[EmailCandidate]:
    return [EmailCandidate(r[0], r[1], r[2], r[3], r[4]) for r in rows]


def emails_from(
    conn: sqlite3.Connection, addresses: Sequence[str], since: dt.datetime, limit: int
) -> list[EmailCandidate]:
    if not addresses:
        return []
    rows = conn.execute(
        EMAILS_FROM_SQL, {"addrs": json.dumps(list(addresses)), "since": iso_utc(since), "limit": limit}
    ).fetchall()
    return _candidates(rows)


def recent_emails(
    conn: sqlite3.Connection, since: dt.datetime, limit: int = CANDIDATES_MAX
) -> list[EmailCandidate]:
    rows = conn.execute(RECENT_EMAILS_SQL, {"since": iso_utc(since), "limit": limit}).fetchall()
    return _candidates(rows)


def related_for(
    conn: sqlite3.Connection, attendees: Sequence[str], organizer: str, title: str, now: dt.datetime
) -> list[EmailCandidate]:
    """addresses = attendees + organizer (already exclude self); since = now - RELATED_DAYS days."""
    since = now - dt.timedelta(days=RELATED_DAYS)
    addresses = list(dict.fromkeys([*attendees, *([organizer] if organizer else [])]))
    by_address = emails_from(conn, addresses, since, RELATED_MAX)
    words = title_words(title)
    recent = recent_emails(conn, since) if words and len(by_address) < RELATED_MAX else []
    return rank_related(by_address, recent, words)


def pending_vip(conn: sqlite3.Connection, since: dt.datetime) -> VipPending:
    where = "level = 'vip' AND archived_at IS NULL AND duplicate_of IS NULL AND received_at >= ?"
    count = conn.execute(f"SELECT COUNT(*) FROM emails WHERE {where}", (iso_utc(since),)).fetchone()[0]
    rows = conn.execute(
        f"SELECT from_name, from_addr, subject, received_at FROM emails WHERE {where} "
        "ORDER BY received_at DESC, id DESC LIMIT ?",
        (iso_utc(since), VIP_MAX),
    ).fetchall()
    items = tuple((r[0] or r[1], r[2]) for r in rows)
    return VipPending(count=count, items=items)
