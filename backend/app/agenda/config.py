"""Calendar file (specs/calendar/prd.md "Configuration"): startup I/O, read once by create_app.

``client_id``, ``client_secret`` and ``refresh_token`` live only here and in memory: never in ``repr``,
logs or error messages. YAML parser errors are re-raised with only the line/column (they quote the source).
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

log = logging.getLogger(__name__)

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # same order as date.weekday()
MAX_CALENDARS = 10
MAX_DAYS_AHEAD = 29  # last day (from today) that the API and the actions may look at
CALENDAR_ID_MAX = 256
MinuteRange = tuple[int, int]  # minutes since local midnight, start < end, end <= 1440

REQUIRED = ("client_id", "client_secret", "refresh_token", "working_hours")
OPTIONAL = ("calendar_ids", "min_free_minutes", "sync_minutes")
_SECRETS = ("client_id", "client_secret", "refresh_token")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SPACE = re.compile(r"\s")
_RANGE = re.compile(r"(\d{2}):(\d{2})-(\d{2}):(\d{2})")


@dataclass(frozen=True)
class CalendarConfig:
    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)  # secret
    refresh_token: str = field(repr=False)  # secret
    calendar_ids: tuple[str, ...] = ("primary",)
    working_hours: Mapping[str, tuple[MinuteRange, ...]] = field(default_factory=dict)  # all 7 keys
    min_free_minutes: int = 30
    sync_minutes: int = 10

    def hours_for(self, day: dt.date) -> tuple[MinuteRange, ...]:
        """Working ranges of ``day`` (by weekday); ``()`` on a non-working day."""
        return self.working_hours.get(DAYS[day.weekday()], ())


def _minutes(hh: str, mm: str, *, allow_24: bool) -> int:
    h, m = int(hh), int(mm)
    if m > 59 or h > 24 or (h == 24 and (m != 0 or not allow_24)):
        raise ValueError
    return h * 60 + m


def _one_range(text: str) -> MinuteRange:
    match = _RANGE.fullmatch(text)
    bad = ValueError(f"invalid range {text!r} (use HH:MM-HH:MM)")
    if not match:
        raise bad
    try:
        start = _minutes(match[1], match[2], allow_24=False)
        end = _minutes(match[3], match[4], allow_24=True)
    except ValueError:
        raise bad from None
    if start >= end:
        raise ValueError(f"invalid range {text!r} (start must be before end)")
    return (start, end)


def parse_ranges(value: str | list[str] | None) -> tuple[MinuteRange, ...]:
    """'09:00-14:00, 15:00-18:00' or a list of such strings -> sorted ranges; ValueError on bad input."""
    if value is None:
        return ()
    if isinstance(value, str):
        chunks = [value]
    elif isinstance(value, list) and all(isinstance(v, str) for v in value):
        chunks = value
    else:
        raise ValueError("expected a string of ranges or a list of range strings")
    ranges = sorted(_one_range(part.strip()) for chunk in chunks for part in chunk.split(",") if part.strip())
    for (_, prev_end), (start, _) in zip(ranges, ranges[1:], strict=False):
        if start < prev_end:
            raise ValueError("ranges of one day must not overlap")
    return tuple(ranges)


def format_ranges(ranges: tuple[MinuteRange, ...]) -> list[str]:
    """[(540, 840)] -> ["09:00-14:00"]."""
    return [f"{a // 60:02d}:{a % 60:02d}-{b // 60:02d}:{b % 60:02d}" for a, b in ranges]


def _unreadable(path: Path) -> ValueError:
    return ValueError(
        f"{path}: cannot read the calendar file (permission denied); it needs owner root:assistant, "
        "mode 640, inside /etc/assistant owned root:assistant with mode 750"
    )


def _parse(path: Path, raw: bytes) -> Any:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{path}: the file is not valid UTF-8") from None
    yaml = YAML(typ="safe", pure=True)
    yaml.allow_duplicate_keys = False
    try:
        return yaml.load(text)
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        where = f"line {mark.line + 1}, column {mark.column + 1}" if mark else "unknown position"
        raise ValueError(f"{path}: invalid YAML at {where}") from None  # never chain: it quotes the source


def _secret(path: Path, key: str, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{path}: {key} must be a non-empty string")
    if _SPACE.search(value) or _CONTROL.search(value):  # never echo the value
        raise ValueError(f"{path}: {key} must not contain whitespace or control characters")
    return value


def _calendar_ids(path: Path, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_CALENDARS:
        raise ValueError(f"{path}: calendar_ids must be a list of 1 to {MAX_CALENDARS} ids")
    for item in value:
        if not isinstance(item, str) or not item or len(item) > CALENDAR_ID_MAX or _CONTROL.search(item):
            raise ValueError(
                f"{path}: calendar_ids: each id must be a non-empty string of at most {CALENDAR_ID_MAX} "
                "characters without control characters"
            )
    if len(set(value)) != len(value):
        raise ValueError(f"{path}: calendar_ids: ids must be unique")
    return tuple(value)


def _working_hours(path: Path, value: Any) -> dict[str, tuple[MinuteRange, ...]]:
    if not isinstance(value, dict):
        raise ValueError(f"{path}: working_hours must be a mapping of days (mon..sun) to ranges")
    for key in value:
        if key not in DAYS:
            raise ValueError(f"{path}: working_hours.{str(key)[:40]}: unknown day (use {', '.join(DAYS)})")
    hours: dict[str, tuple[MinuteRange, ...]] = {}
    for day in DAYS:
        try:
            hours[day] = parse_ranges(value.get(day))
        except ValueError as exc:
            raise ValueError(f"{path}: working_hours.{day}: {exc}") from None
    return hours


def _integer(path: Path, key: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{path}: {key} must be an integer from {low} to {high}")
    return value


def load_calendar_config(path: Path | None, *, explicit: bool = False) -> CalendarConfig | None:
    """The calendar configuration; ``None`` (logged) when the calendar is disabled.

    Disabled: ``path`` is None, the file is missing, or the document is empty / only comments. An
    unreadable file (``PermissionError``) disables the calendar with a WARNING when the path is the default
    one, and raises ``ValueError`` when ``explicit``. Any other problem raises ``ValueError`` naming the
    file and the key. Both the existence check and the read sit inside the ``PermissionError`` handling
    (``stat`` fails with EACCES when the parent directory is not searchable)."""
    if path is None:
        log.info("calendar disabled: no calendar file configured")
        return None
    try:
        try:
            path.stat()
            with path.open("rb") as fh:
                raw = fh.read()
        except (FileNotFoundError, NotADirectoryError):
            log.info("calendar disabled: %s not found", path)
            return None
    except PermissionError:
        if explicit:
            raise _unreadable(path) from None
        log.warning(
            "calendar disabled: cannot read %s; re-run deploy/setup_assistant.sh (needs root:assistant 640 "
            "on the file)",
            path,
        )
        return None
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        raise ValueError(f"{path}: cannot read the calendar file ({reason})") from None
    data = _parse(path, raw)
    if data is None:
        log.info("calendar disabled: %s is empty", path)
        return None
    if not isinstance(data, dict):
        raise ValueError(f"{path}: the top level must be a mapping")
    for key in data:
        if key not in REQUIRED + OPTIONAL:
            raise ValueError(f"{path}: unknown key {str(key)[:40]!r}")
    for key in REQUIRED:
        if key not in data:
            raise ValueError(f"{path}: missing required key {key!r}")
    secrets = {key: _secret(path, key, data[key]) for key in _SECRETS}
    config = CalendarConfig(
        calendar_ids=_calendar_ids(path, data["calendar_ids"]) if "calendar_ids" in data else ("primary",),
        working_hours=_working_hours(path, data["working_hours"]),
        min_free_minutes=_integer(path, "min_free_minutes", data.get("min_free_minutes", 30), 5, 480),
        sync_minutes=_integer(path, "sync_minutes", data.get("sync_minutes", 10), 5, 15),
        **secrets,
    )
    log.info("calendar configured: %d calendar(s)", len(config.calendar_ids))
    return config
