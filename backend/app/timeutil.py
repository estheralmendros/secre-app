"""Time helpers: UTC ISO timestamps; schedules and day/time conditions in Europe/Madrid."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

MADRID = ZoneInfo("Europe/Madrid")


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def iso_utc(t: dt.datetime) -> str:
    return t.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> dt.datetime:
    """Parse an ISO-8601 timestamp that carries an offset (``Z`` included); returns an aware UTC datetime.

    Raises ValueError for garbage and for naive timestamps (no offset)."""
    t = dt.datetime.fromisoformat(s)
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError(f"timestamp without an offset: {s!r}")
    return t.astimezone(dt.UTC)
