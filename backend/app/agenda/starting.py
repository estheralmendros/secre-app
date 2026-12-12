"""``calendar.event_starting`` publisher (specs/calendar/prd3.md section 3)."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from app import db
from app.agenda import store
from app.agenda.related import EmailCandidate
from app.bus import BusFull, Event
from app.timeutil import MADRID, iso_utc

if TYPE_CHECKING:
    from app.agenda.service import CalendarService

log = logging.getLogger(__name__)

EVENT_TYPE = "calendar.event_starting"


@dataclass(frozen=True)
class UpcomingEvent:
    google_id: str
    calendar_id: str
    title: str
    location: str
    start: dt.datetime  # aware UTC
    end: dt.datetime
    attendees: tuple[str, ...]
    organizer: str
    html_link: str | None


def due_starts(
    upcoming: Sequence[UpcomingEvent], lead_minutes: Iterable[int], now: dt.datetime
) -> list[tuple[UpcomingEvent, int]]:
    """Pairs with ``start - N <= now < start``, ordered by start, then N. Pure."""
    leads = sorted(set(lead_minutes))
    pairs = [
        (ev, n) for ev in upcoming for n in leads if ev.start - dt.timedelta(minutes=n) <= now < ev.start
    ]
    pairs.sort(key=lambda p: (p[0].start, p[1]))
    return pairs


def event_data(ev: UpcomingEvent, minutes_before: int, related: Sequence[EmailCandidate]) -> dict[str, Any]:
    """The ``calendar.event_starting`` event contract (prd.md). Pure."""
    start, end = ev.start.astimezone(MADRID), ev.end.astimezone(MADRID)
    return {
        "event_id": ev.google_id,
        "calendar_id": ev.calendar_id,
        "title": ev.title,
        "start": iso_utc(ev.start),
        "end": iso_utc(ev.end),
        "start_local": start.strftime("%H:%M"),
        "end_local": end.strftime("%H:%M"),
        "date_local": start.date().isoformat(),
        "location": ev.location,
        "attendees": list(ev.attendees),
        "organizer": ev.organizer,
        "html_link": ev.html_link,
        "minutes_before": minutes_before,
        "related_emails": [
            {
                "email_id": r.email_id,
                "from_name": r.from_name,
                "from_addr": r.from_addr,
                "subject": r.subject,
                "received_at": r.received_at,
            }
            for r in related
        ],
    }


def _to_upcoming(item: store.DayItem) -> UpcomingEvent:
    return UpcomingEvent(
        google_id=item.google_id,
        calendar_id=item.calendar_id,
        title=item.title,
        location=item.location,
        start=item.start,
        end=item.end,
        attendees=item.attendees,
        organizer=item.organizer,
        html_link=item.html_link,
    )


def _load_upcoming(service: CalendarService, now: dt.datetime, horizon: dt.datetime) -> list[UpcomingEvent]:
    assert service.config is not None
    with service._pool.connection() as conn:
        items = store.upcoming_timed(conn, service.config.calendar_ids, now, horizon)
    return [_to_upcoming(i) for i in items]


def _mark(
    service: CalendarService, ev: UpcomingEvent, n: int, now: dt.datetime
) -> list[EmailCandidate] | None:
    """One DB call: dedupe row in a transaction; related mail read after the commit. None = already marked."""
    with service._pool.connection() as conn:
        with db.transaction(conn):
            fresh = store.mark_notified(conn, ev.google_id, ev.start, n, now)
        if not fresh:
            return None
        return store.related_for(conn, ev.attendees, ev.organizer, ev.title, now)


def _unmark(service: CalendarService, ev: UpcomingEvent, n: int) -> None:
    with service._pool.connection() as conn:
        with db.transaction(conn):
            store.unmark_notified(conn, ev.google_id, ev.start, n)


def _slot(service: CalendarService):
    return service._db_slot()


async def publish_due(service: CalendarService, now: dt.datetime) -> int:
    """Publish every due (event, N) not yet notified; returns how many were published."""
    lead = service.lead_minutes
    if not lead or service.config is None or service._bus is None:
        return 0
    horizon = now + dt.timedelta(minutes=max(lead))
    async with _slot(service):
        upcoming = await asyncio.to_thread(_load_upcoming, service, now, horizon)
    published = 0
    for ev, n in due_starts(upcoming, lead, now):
        async with _slot(service):
            related = await asyncio.to_thread(_mark, service, ev, n, now)
        if related is None:
            continue
        try:
            service._bus.publish(Event(EVENT_TYPE, now, None, event_data(ev, n, related)))
        except BusFull:
            log.warning("calendar.event_starting not published (bus full): %s in %d min", ev.google_id, n)
            with contextlib.suppress(Exception):
                async with _slot(service):
                    await asyncio.to_thread(_unmark, service, ev, n)
            continue
        published += 1
    return published
