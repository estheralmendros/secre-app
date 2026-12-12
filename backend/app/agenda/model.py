"""Pure normalization of Google Calendar items (specs/calendar/prd2.md section 3). No I/O."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.timeutil import MADRID, parse_iso

TITLE_MAX = 300
LOCATION_MAX = 300
ATTENDEES_MAX = 50
LINK_MAX = 1000
WINDOW_DAYS = 30

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


@dataclass(frozen=True)
class CalendarEvent:
    calendar_id: str
    google_id: str
    title: str
    location: str
    start: dt.datetime  # aware UTC
    end: dt.datetime  # aware UTC
    all_day: bool
    start_date: dt.date | None  # all-day only
    end_date: dt.date | None  # all-day only, exclusive
    transparent: bool
    attendees: tuple[str, ...]  # lowercased, self and resources excluded, order kept, deduped
    organizer: str  # lowercased; '' when self or absent
    html_link: str | None


def local_midnight(day: dt.date) -> dt.datetime:
    """Aware UTC of 00:00 Europe/Madrid on ``day``."""
    return dt.datetime(day.year, day.month, day.day, tzinfo=MADRID).astimezone(dt.UTC)


def sync_window(now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    today = now.astimezone(MADRID).date()
    return local_midnight(today), local_midnight(today + dt.timedelta(days=WINDOW_DAYS))


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    value = _CONTROL.sub(" ", value).strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _people(item: Mapping[str, Any]) -> tuple[bool, tuple[str, ...]]:
    """(declined by me, attendees)."""
    declined = False
    seen: dict[str, None] = {}
    raw = item.get("attendees")
    for a in raw if isinstance(raw, list) else []:
        a = _mapping(a)
        if a.get("self") is True:
            if a.get("responseStatus") == "declined":
                declined = True
            continue
        email = a.get("email")
        if a.get("resource") is True or not isinstance(email, str):
            continue
        email = email.strip().lower()
        if email and len(seen) < ATTENDEES_MAX:
            seen.setdefault(email)
    return declined, tuple(seen)


def _bounds(
    item: Mapping[str, Any],
) -> tuple[dt.datetime, dt.datetime, dt.date | None, dt.date | None] | None:
    start, end = _mapping(item.get("start")), _mapping(item.get("end"))
    try:
        if isinstance(start.get("dateTime"), str):
            s = parse_iso(start["dateTime"])
            if not isinstance(end.get("dateTime"), str):
                return None
            e = parse_iso(end["dateTime"])
            return (s, e, None, None) if e >= s else None
        if isinstance(start.get("date"), str):
            sd = dt.date.fromisoformat(start["date"])
            ed = None
            if isinstance(end.get("date"), str):
                ed = dt.date.fromisoformat(end["date"])
            if ed is None or ed <= sd:
                ed = sd + dt.timedelta(days=1)
            return local_midnight(sd), local_midnight(ed), sd, ed
    except ValueError:
        return None
    return None


def normalize(item: Mapping[str, Any], calendar_id: str) -> CalendarEvent | None:
    if not isinstance(item, Mapping):
        return None
    google_id = item.get("id")
    if not isinstance(google_id, str) or not google_id:
        return None
    if item.get("status") == "cancelled" or item.get("eventType") == "workingLocation":
        return None
    declined, attendees = _people(item)
    if declined:
        return None
    bounds = _bounds(item)
    if bounds is None:
        return None
    start, end, start_date, end_date = bounds
    organizer = _mapping(item.get("organizer"))
    org = organizer.get("email")
    org = "" if organizer.get("self") is True or not isinstance(org, str) else org.strip().lower()
    link = item.get("htmlLink")
    if not (isinstance(link, str) and link.startswith("https://") and len(link) <= LINK_MAX):
        link = None
    return CalendarEvent(
        calendar_id=calendar_id,
        google_id=google_id,
        title=_text(item.get("summary"), TITLE_MAX),
        location=_text(item.get("location"), LOCATION_MAX),
        start=start,
        end=end,
        all_day=start_date is not None,
        start_date=start_date,
        end_date=end_date,
        transparent=item.get("transparency") == "transparent",
        attendees=attendees,
        organizer=org,
        html_link=link,
    )
