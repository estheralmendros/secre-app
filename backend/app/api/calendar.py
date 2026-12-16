"""GET /api/v1/calendar/{today,free-slots,status} (specs/calendar/prd3.md section 6)."""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from app.agenda import store
from app.agenda.config import MAX_DAYS_AHEAD, CalendarConfig, format_ranges
from app.agenda.slots import FreeSlot, day_slots, local_hhmm
from app.api.deps import get_conn, get_now
from app.api.errors import ApiError, validation
from app.timeutil import MADRID, iso_utc

router = APIRouter(prefix="/api/v1/calendar", tags=["calendar"])


def _config(request: Request) -> CalendarConfig:
    config = request.app.state.calendar_config
    if config is None:
        raise ApiError(
            409,
            "CALENDAR_DISABLED",
            "El calendario no está configurado (ver /etc/assistant/calendar.yml).",
            {},
        )
    return config


def _local(t: dt.datetime) -> str:
    return t.astimezone(MADRID).strftime("%H:%M")


def _slot(s: FreeSlot, day: dt.date) -> dict[str, Any]:
    return {
        "start": iso_utc(s.start),
        "end": iso_utc(s.end),
        "start_local": local_hhmm(s.start, day),
        "end_local": local_hhmm(s.end, day),
        "minutes": s.minutes,
    }


def _sync(request: Request) -> dict[str, Any]:
    service = request.app.state.services.get("calendar")
    if service is None:
        return {"last_success_at": None, "last_error": None}
    st = service.status()
    return {
        "last_success_at": iso_utc(st.last_success_at) if st.last_success_at else None,
        "last_error": st.last_error,
    }


def _slots(
    conn: sqlite3.Connection, config: CalendarConfig, day: dt.date, now: dt.datetime, min_minutes: int | None
) -> tuple[store.DayView, list[dict[str, Any]]]:
    view = store.day_view(conn, config.calendar_ids, day)
    slots = day_slots(view, config, day, now if day == now.astimezone(MADRID).date() else None, min_minutes)
    return view, [_slot(s, day) for s in slots or []]


@router.get("/today")
def today(
    request: Request,
    config: CalendarConfig = Depends(_config),
    conn: sqlite3.Connection = Depends(get_conn),
    now: dt.datetime = Depends(get_now),
) -> dict[str, Any]:
    day = now.astimezone(MADRID).date()
    view, slots = _slots(conn, config, day, now, None)
    return {
        "date": day.isoformat(),
        "timezone": "Europe/Madrid",
        "events": [
            {
                "event_id": i.google_id,
                "calendar_id": i.calendar_id,
                "title": i.title,
                "start": iso_utc(i.start),
                "end": iso_utc(i.end),
                "start_local": _local(i.start),
                "end_local": _local(i.end),
                "location": i.location,
                "attendees": list(i.attendees),
                "organizer": i.organizer,
                "html_link": i.html_link,
                "transparent": i.transparent,
            }
            for i in view.timed
        ],
        "all_day": [
            {
                "event_id": i.google_id,
                "calendar_id": i.calendar_id,
                "title": i.title,
                "start_date": i.start_date.isoformat() if i.start_date else None,
                "end_date": i.end_date.isoformat() if i.end_date else None,
            }
            for i in view.all_day
        ],
        "working_hours": format_ranges(config.hours_for(day)),
        "min_free_minutes": config.min_free_minutes,
        "free_slots": slots,
        "sync": _sync(request),
    }


@router.get("/next")
def next_event(
    request: Request,
    config: CalendarConfig = Depends(_config),
    conn: sqlite3.Connection = Depends(get_conn),
    now: dt.datetime = Depends(get_now),
) -> dict[str, Any]:
    item, related = store.next_meeting(conn, config.calendar_ids, now)
    event = None
    if item is not None:
        event = {
            "event_id": item.google_id,
            "calendar_id": item.calendar_id,
            "title": item.title,
            "start": iso_utc(item.start),
            "end": iso_utc(item.end),
            "start_local": _local(item.start),
            "end_local": _local(item.end),
            "location": item.location,
            "attendees": list(item.attendees),
            "organizer": item.organizer,
            "html_link": item.html_link,
            "starts_in_minutes": int((item.start - now).total_seconds() // 60),
        }
    return {
        "event": event,
        "related": [
            {
                "id": r.email_id,
                "from_name": r.from_name,
                "from_addr": r.from_addr,
                "subject": r.subject,
                "received_at": r.received_at,
            }
            for r in related
        ],
        "sync": _sync(request),
    }


@router.get("/free-slots")
def free_slots(
    request: Request,
    config: CalendarConfig = Depends(_config),
    date: dt.date | None = None,
    min_minutes: Annotated[int | None, Query(ge=5, le=480)] = None,
    conn: sqlite3.Connection = Depends(get_conn),
    now: dt.datetime = Depends(get_now),
) -> dict[str, Any]:
    first = now.astimezone(MADRID).date()
    last = first + dt.timedelta(days=MAX_DAYS_AHEAD)
    day = date or first
    if not first <= day <= last:
        raise validation(f"La fecha debe estar entre {first.isoformat()} y {last.isoformat()}.", "date")
    minimum = config.min_free_minutes if min_minutes is None else min_minutes
    _, slots = _slots(conn, config, day, now, minimum)
    return {
        "date": day.isoformat(),
        "min_minutes": minimum,
        "working_hours": format_ranges(config.hours_for(day)),
        "free_slots": slots,
        "sync": _sync(request),
    }


@router.get("/status")
def calendar_status(request: Request) -> dict[str, Any]:
    service = request.app.state.services.get("calendar")
    if service is None or not service.enabled:
        return {
            "enabled": False,
            "sync_minutes": None,
            "last_sync_at": None,
            "last_success_at": None,
            "last_error": None,
            "error_kind": None,
            "consecutive_failures": 0,
            "calendars": [],
        }
    st = service.status()
    ts = lambda t: iso_utc(t) if t else None  # noqa: E731
    return {
        "enabled": True,
        "sync_minutes": st.sync_minutes,
        "last_sync_at": ts(st.last_sync_at),
        "last_success_at": ts(st.last_success_at),
        "last_error": st.last_error,
        "error_kind": st.error_kind,
        "consecutive_failures": st.consecutive_failures,
        "calendars": [
            {
                "id": c.calendar_id,
                "events": c.event_count,
                "last_success_at": ts(c.last_success_at),
                "last_error": c.last_error,
            }
            for c in st.calendars
        ],
    }
