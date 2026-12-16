"""Spanish relative dates for voice commands and rules (specs/phone-signals/prd3.md section 2). Pure."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from app.timeutil import MADRID
from app.voice.normalize import fold

PARTS_OF_DAY = {"mañana": (8 * 60, 14 * 60), "tarde": (14 * 60, 20 * 60), "noche": (20 * 60, 24 * 60)}

_WEEKDAYS = ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")
_WEEKDAY_NAMES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_NUMBERS = {"un": 1, "una": 1, "dos": 2, "tres": 3}
MAX_DURATION = dt.timedelta(hours=72)

_PREFIX = re.compile(r"^(?:para\s+)?(?:el\s+)?")
_PART = re.compile(r"(?:^|\s)por la (mañana|manana|tarde|noche)$")
_NEXT_WEEK = re.compile(r"^(\w+?)(?: de la semana que viene| que viene)$")
_MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)  # folded; "setiembre" is also accepted
_DE_MONTH = re.compile(r"^(\d{1,2}) de (\w+)(?: de (\d{4}))?$")
_DMY = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{4}))?$")
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_UNTIL_CLOCK = re.compile(r"^hasta las? (\d{1,2})(?::(\d{2}))?(?: de la (mañana|manana|tarde|noche))?$")
_DURATION = re.compile(r"^durante (?:(media) hora|(\d{1,4}|un|una|dos|tres) (horas?|minutos?|min))$")


@dataclass(frozen=True)
class DayRef:
    day: dt.date
    part: str | None  # "mañana" | "tarde" | "noche" | None


class DateParseError(ValueError):
    def __init__(self, text: str, message: str):
        super().__init__(message)
        self.text = text
        self.message = message


def _day_error(text: str) -> DateParseError:
    return DateParseError(
        text, f"No entiendo la fecha «{text}». Prueba con «hoy», «mañana», «el jueves» o «18/12»."
    )


def _date_or_none(year: int, month: int, day: int) -> dt.date | None:
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _month_number(name: str) -> int | None:
    name = "septiembre" if name == "setiembre" else name
    return _MONTHS.index(name) + 1 if name in _MONTHS else None


def _resolve_dmy(today: dt.date, dd: int, mm: int, year: str | None) -> dt.date | None:
    """``dd/mm[/yyyy]`` or ``d de <mes> [de yyyy]``: without a year, the next occurrence on or after today."""
    if year:
        return _date_or_none(int(year), mm, dd)
    candidates = (_date_or_none(today.year + k, mm, dd) for k in range(5))  # 29/02 skips years
    return next((c for c in candidates if c is not None and c >= today), None)


def parse_day(text: str | None, today: dt.date) -> DayRef:
    original = (text or "").strip()
    s = fold(original)
    if not s:
        return DayRef(today, None)
    part = None
    m = _PART.search(s)
    if m:
        part = "mañana" if m.group(1) == "manana" else m.group(1)
        s = s[: m.start()].strip()
    stripped = _PREFIX.sub("", s)
    if not stripped:
        if s or part is None:
            raise _day_error(original)
        return DayRef(today, part)
    s = stripped

    day: dt.date | None = None
    if s == "hoy":
        day = today
    elif s in ("mañana", "manana"):
        day = today + dt.timedelta(days=1)
    elif s in ("pasado mañana", "pasado manana"):
        day = today + dt.timedelta(days=2)
    elif s in _WEEKDAYS:
        day = today + dt.timedelta(days=(_WEEKDAYS.index(s) - today.weekday()) % 7)
    elif (m := _NEXT_WEEK.match(s)) and m.group(1) in _WEEKDAYS:
        delta = (_WEEKDAYS.index(m.group(1)) - today.weekday()) % 7
        day = today + dt.timedelta(days=delta or 7)
    elif m := _DMY.match(s):
        day = _resolve_dmy(today, int(m.group(1)), int(m.group(2)), m.group(3))
    elif (m := _DE_MONTH.match(s)) and (month := _month_number(m.group(2))):
        day = _resolve_dmy(today, int(m.group(1)), month, m.group(3))
    elif m := _ISO.match(s):
        day = _date_or_none(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if day is None:
        raise _day_error(original)
    return DayRef(day, part)


def check_range(day: dt.date, today: dt.date, max_days: int) -> None:
    last = today + dt.timedelta(days=max_days)
    if day < today or day > last:
        raise DateParseError(
            day.isoformat(), f"Solo puedo mirar desde hoy hasta el {last.day:02d}/{last.month:02d}."
        )


def day_label(day: dt.date, today: dt.date) -> str:
    delta = (day - today).days
    if delta == 0:
        return "hoy"
    if delta == 1:
        return "mañana"
    return f"el {_WEEKDAY_NAMES[day.weekday()]} {day.day}"


def _until_error(text: str) -> DateParseError:
    return DateParseError(text, f"No entiendo «{text}». Prueba con «hasta las 8» o «durante 2 horas».")


def _at(date: dt.date, hour: int, minute: int) -> dt.datetime:
    return dt.datetime(date.year, date.month, date.day, hour, minute, tzinfo=MADRID).astimezone(dt.UTC)


def parse_until(text: str, now: dt.datetime) -> dt.datetime:
    original = (text or "").strip()
    s = fold(original)
    now_utc = now.astimezone(dt.UTC)
    today = now.astimezone(MADRID).date()

    if s in ("hasta mañana", "hasta manana"):
        return _at(today + dt.timedelta(days=1), 8, 0)

    if m := _DURATION.match(s):
        if m.group(1):
            delta = dt.timedelta(minutes=30)
        else:
            raw = m.group(2)
            amount = int(raw) if raw.isdigit() else _NUMBERS[raw]
            unit = m.group(3)
            delta = dt.timedelta(hours=amount) if unit.startswith("hora") else dt.timedelta(minutes=amount)
        if not dt.timedelta(minutes=1) <= delta <= MAX_DURATION:
            raise _until_error(original)
        return now_utc + delta

    if m := _UNTIL_CLOCK.match(s):
        hour, minute, suffix = int(m.group(1)), int(m.group(2) or 0), m.group(3)
        if minute > 59 or hour > 23:
            raise _until_error(original)
        if suffix:
            if not 1 <= hour <= 12:
                raise _until_error(original)
            if suffix in ("mañana", "manana"):
                hours = [hour]
            elif suffix == "noche" and hour == 12:
                hours = [0]  # "las 12 de la noche" is midnight
            else:
                hours = [hour + 12 if hour < 12 else hour]
        elif 1 <= hour <= 12:
            hours = [hour % 12, hour % 12 + 12]
        else:
            hours = [hour]
        candidates = [_at(today + dt.timedelta(days=offset), h, minute) for offset in (0, 1) for h in hours]
        return min(c for c in candidates if c > now_utc)

    raise _until_error(original)
