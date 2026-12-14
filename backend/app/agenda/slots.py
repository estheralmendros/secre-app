"""Free-slot computation (specs/calendar/prd3.md section 1). Pure: no I/O, ``now`` is a parameter."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.agenda.config import CalendarConfig, MinuteRange
from app.timeutil import MADRID

if TYPE_CHECKING:
    from app.agenda.store import DayView

Interval = tuple[dt.datetime, dt.datetime]  # aware UTC, start < end


@dataclass(frozen=True)
class FreeSlot:
    start: dt.datetime  # aware UTC
    end: dt.datetime

    @property
    def minutes(self) -> int:
        """Whole minutes of real (UTC) time."""
        return int((self.end - self.start).total_seconds() // 60)


def _local(day: dt.date, minute: int) -> dt.datetime:
    """Aware UTC of ``minute`` minutes after local midnight of ``day`` (1440 = next day 00:00)."""
    base = dt.datetime(day.year, day.month, day.day)
    naive = base + dt.timedelta(minutes=minute)
    return naive.replace(tzinfo=MADRID).astimezone(dt.UTC)


def working_intervals(day: dt.date, ranges: tuple[MinuteRange, ...]) -> list[Interval]:
    return [(_local(day, a), _local(day, b)) for a, b in ranges]


def _merge(busy: Iterable[Interval]) -> list[Interval]:
    merged: list[list[dt.datetime]] = []
    for start, end in sorted(busy):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(s, e) for s, e in merged]


def _ceil_minute(t: dt.datetime) -> dt.datetime:
    floor = t.replace(second=0, microsecond=0)
    return floor if floor == t else floor + dt.timedelta(minutes=1)


def free_slots(
    day: dt.date,
    ranges: tuple[MinuteRange, ...],
    busy: Iterable[Interval],
    min_minutes: int,
    now: dt.datetime | None = None,
) -> list[FreeSlot]:
    blocked = _merge(busy)
    floor = _ceil_minute(now.astimezone(dt.UTC)) if now is not None else None
    out: list[FreeSlot] = []
    for start, end in working_intervals(day, ranges):
        if floor is not None and floor > start:
            start = floor
        cursor = start
        for b_start, b_end in blocked:
            if b_end <= cursor:
                continue
            if b_start >= end:
                break
            if b_start > cursor:
                out.append(FreeSlot(cursor, b_start))
            cursor = max(cursor, b_end)
        if cursor < end:
            out.append(FreeSlot(cursor, end))
    return sorted((s for s in out if s.minutes >= min_minutes), key=lambda s: s.start)


def local_hhmm(t: dt.datetime, day: dt.date) -> str:
    """``HH:MM`` in Madrid; ``24:00`` for the midnight that ends ``day`` (or later)."""
    local = t.astimezone(MADRID)
    if local.date() > day:
        return "24:00"
    if local.date() < day:
        return "00:00"
    return local.strftime("%H:%M")


def day_slots(
    view: DayView,
    config: CalendarConfig,
    day: dt.date,
    now: dt.datetime | None,
    min_minutes: int | None = None,
    ranges: tuple[MinuteRange, ...] | None = None,
) -> list[FreeSlot] | None:
    """None on a non-working day; uses config.min_free_minutes when min_minutes is None.

    ``ranges`` replaces the configured working hours of ``day`` (e.g. a part of the day)."""
    if ranges is None:
        ranges = config.hours_for(day)
    if not ranges:
        return None
    minimum = config.min_free_minutes if min_minutes is None else min_minutes
    busy = [(i.start, i.end) for i in view.timed if not i.transparent and not i.all_day and i.start < i.end]
    return free_slots(day, ranges, busy, minimum, now)
