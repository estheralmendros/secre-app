"""Morning summary text (specs/calendar/prd3.md section 4). Pure."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.agenda.slots import FreeSlot, local_hhmm
from app.timeutil import MADRID

if TYPE_CHECKING:
    from app.agenda.related import EmailCandidate
    from app.agenda.store import DayItem, DayView

LINE_MAX_CHARS = 100
BODY_MAX_BYTES = 3500  # ntfy's default limit is 4096 bytes (same budget as mail/digest.py)
TIMED_MAX = 15
ALL_DAY_MAX = 5
VIP_MAX = 5
WEEKDAYS_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MONTHS_ES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
    "septiembre", "octubre", "noviembre", "diciembre",
)  # fmt: skip


@dataclass(frozen=True)
class VipPending:
    count: int
    items: tuple[tuple[str, str], ...]  # (sender = from_name or from_addr, subject), newest first


def _cut(line: str) -> str:
    return line if len(line) <= LINE_MAX_CHARS else line[: LINE_MAX_CHARS - 1] + "…"


def _timed_line(item: DayItem, day: dt.date) -> str:
    line = f"{local_hhmm(item.start, day)}-{local_hhmm(item.end, day)} {item.title or '(sin título)'}"
    if item.location:
        line += f" · {item.location}"
    if item.transparent:
        line += " (libre)"
    return _cut(line)


def _size(lines: Sequence[str]) -> int:
    return len("\n".join(lines).encode())


def format_summary(
    day: dt.date,
    view: DayView,
    slots: Sequence[FreeSlot] | None,
    min_minutes: int,
    vip: VipPending | None,
    is_today: bool = True,
) -> tuple[str, str]:
    title = f"Agenda del {WEEKDAYS_ES[day.weekday()]} {day.day} de {MONTHS_ES[day.month - 1]}"

    # Tail: everything after the meetings; the meetings block is shrunk first when over budget.
    tail: list[str] = []
    for item in view.all_day[:ALL_DAY_MAX]:
        tail.append(_cut(f"Todo el día: {item.title or '(sin título)'}"))
    if len(view.all_day) > ALL_DAY_MAX:
        tail.append(f"+{len(view.all_day) - ALL_DAY_MAX} más")
    if slots is None:
        tail.append("Hoy no hay horario laboral" if is_today else "No hay horario laboral ese día")
    elif not slots:
        tail.append(f"Sin huecos libres de {min_minutes} min o más")
    else:
        spans = ", ".join(f"{local_hhmm(s.start, day)}-{local_hhmm(s.end, day)}" for s in slots)
        tail.append(f"Huecos libres ({min_minutes} min o más): {spans}")
    if vip is not None:
        if vip.count <= 0:
            tail.append("Sin correo VIP pendiente")
        else:
            tail.append(f"Correo VIP pendiente ({vip.count}):")
            shown = vip.items[:VIP_MAX]
            tail.extend(_cut(f"{sender} — {subject}") for sender, subject in shown)
            if vip.count > len(shown):
                tail.append(f"+{vip.count - len(shown)} más")

    total = len(view.timed)
    if total == 0:
        head = ["Sin reuniones hoy" if is_today else "Sin reuniones"]
        meetings: list[str] = []
    else:
        head = [f"Reuniones ({total}):"]
        meetings = [_timed_line(i, day) for i in view.timed[:TIMED_MAX]]
    hidden = max(total - TIMED_MAX, 0)

    def assemble() -> list[str]:
        return head + meetings + ([f"+{hidden} más"] if hidden else []) + tail

    while _size(assemble()) > BODY_MAX_BYTES and meetings:
        meetings.pop()
        hidden += 1
    lines = assemble()
    while _size(lines) > BODY_MAX_BYTES and len(lines) > 1:
        lines.pop()
    body = "\n".join(lines)
    if len(body.encode()) > BODY_MAX_BYTES:
        body = body.encode()[:BODY_MAX_BYTES].decode(errors="ignore")
    return title, body


def _day_title(day: dt.date) -> str:
    return f"{WEEKDAYS_ES[day.weekday()]} {day.day} de {MONTHS_ES[day.month - 1]}"


def _fit(lines: list[str]) -> str:
    while _size(lines) > BODY_MAX_BYTES and len(lines) > 1:
        lines.pop()
    body = "\n".join(lines)
    if len(body.encode()) > BODY_MAX_BYTES:
        body = body.encode()[:BODY_MAX_BYTES].decode(errors="ignore")
    return body


def format_free_slots(
    day: dt.date,
    today: dt.date,
    part: str | None,
    slots: Sequence[FreeSlot] | None,
    min_minutes: int,
) -> tuple[str, str]:
    """Free-slot answer for ``calendar.free_slots``; ``slots is None`` means a non-working day."""
    title = "Huecos libres: " + ("hoy, " if day == today else "") + _day_title(day)
    if part:
        title += f" ({part})"
    if slots is None:
        return title, "No hay horario laboral ese día (prueba con «por la mañana» o «por la tarde»)"
    if not slots:
        return title, f"Sin huecos libres de {min_minutes} min o más"
    lines = [f"{local_hhmm(s.start, day)}-{local_hhmm(s.end, day)} ({s.minutes} min)" for s in slots]
    return title, _fit(lines)


def _starts_in(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def format_next(item: DayItem | None, related: Sequence[EmailCandidate], now: dt.datetime) -> tuple[str, str]:
    """Answer for ``calendar.next``; ``item is None`` means no meeting left today."""
    if item is None:
        return "Agenda", "No te quedan reuniones hoy."
    day = item.start.astimezone(MADRID).date()
    start = local_hhmm(item.start, day)
    title = _cut(f"Próxima reunión: {start} {item.title or '(sin título)'}")
    when = f"{start}-{local_hhmm(item.end, day)}"
    if item.location:
        when += f" · {item.location}"
    minutes = int((item.start - now).total_seconds() // 60)
    lines = [_cut(when), f"Empieza en {_starts_in(minutes)}"]
    if related:
        lines.append("Correos relacionados:")
        lines.extend(_cut(f"{r.from_name or r.from_addr} — {r.subject or '(sin asunto)'}") for r in related)
    return title, _fit(lines)
