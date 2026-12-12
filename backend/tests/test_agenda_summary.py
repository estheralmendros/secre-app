"""Morning summary formatting (specs/calendar/prd3.md section 4). Pure."""

import datetime as dt

from app.agenda import summary as sm
from app.agenda.slots import FreeSlot
from app.agenda.store import DayItem, DayView
from app.timeutil import MADRID

MON = dt.date(2026, 12, 14)
WED = dt.date(2026, 12, 16)


def at(h, m=0, day=MON):
    return dt.datetime(day.year, day.month, day.day, h, m, tzinfo=MADRID).astimezone(dt.UTC)


def timed(title, start, end, location="", transparent=False):
    return DayItem("g", "primary", title, location, start, end, False, None, None, transparent, (), "", None)


def all_day(title, day=MON):
    return DayItem(
        "g", "primary", title, "", at(0, day=day), at(0, day=day + dt.timedelta(days=1)), True, day,
        day + dt.timedelta(days=1), False, (), "", None,
    )  # fmt: skip


def slot(a, b, day=MON):
    return FreeSlot(at(*a, day=day), at(*b, day=day))


def test_first_mockup_exactly():
    view = DayView(
        timed=(
            timed("Daily del equipo", at(9, 30), at(10)),
            timed("Revisión trimestral", at(11), at(12), "Sala 2"),
            timed("Llamada con Ana", at(16), at(16, 30)),
        ),
        all_day=(all_day("Vacaciones de Luis"),),
    )
    slots = [slot((9, 0), (9, 30)), slot((10, 0), (11, 0)), slot((12, 0), (14, 0)), slot((15, 0), (16, 0)),
             slot((16, 30), (18, 0))]  # fmt: skip
    vip = sm.VipPending(2, (("Ana García", "Reunión del jueves"), ("Banco Ejemplo", "Aviso importante")))
    title, body = sm.format_summary(MON, view, slots, 30, vip)
    assert title == "Agenda del lunes 14 de diciembre"
    assert body == (
        "Reuniones (3):\n"
        "09:30-10:00 Daily del equipo\n"
        "11:00-12:00 Revisión trimestral · Sala 2\n"
        "16:00-16:30 Llamada con Ana\n"
        "Todo el día: Vacaciones de Luis\n"
        "Huecos libres (30 min o más): 09:00-09:30, 10:00-11:00, 12:00-14:00, 15:00-16:00, 16:30-18:00\n"
        "Correo VIP pendiente (2):\n"
        "Ana García — Reunión del jueves\n"
        "Banco Ejemplo — Aviso importante"
    )


def test_second_mockup_exactly():
    view = DayView(timed=(), all_day=())
    slots = [slot((9, 0), (14, 0), WED), slot((15, 0), (18, 0), WED)]
    title, body = sm.format_summary(WED, view, slots, 30, sm.VipPending(0, ()))
    assert title == "Agenda del miércoles 16 de diciembre"
    assert body == (
        "Sin reuniones hoy\n"
        "Huecos libres (30 min o más): 09:00-14:00, 15:00-18:00\n"
        "Sin correo VIP pendiente"
    )


def test_vip_none_omits_section_and_slot_variants():
    view = DayView(timed=(), all_day=())
    assert sm.format_summary(MON, view, None, 30, None)[1] == "Sin reuniones hoy\nHoy no hay horario laboral"
    assert sm.format_summary(MON, view, [], 45, None)[1] == (
        "Sin reuniones hoy\nSin huecos libres de 45 min o más"
    )


def test_untitled_transparent_and_clamped_times():
    view = DayView(
        timed=(
            timed("", at(10), at(11)),
            timed("Foco", at(12), at(13), "Casa", transparent=True),
            timed("Viaje", at(20, day=MON - dt.timedelta(days=1)), at(8)),
            timed("Congreso", at(22), at(9, day=MON + dt.timedelta(days=1))),
        ),
        all_day=(),
    )
    lines = sm.format_summary(MON, view, None, 30, None)[1].splitlines()
    assert "10:00-11:00 (sin título)" in lines
    assert "12:00-13:00 Foco · Casa (libre)" in lines
    assert "00:00-08:00 Viaje" in lines
    assert "22:00-24:00 Congreso" in lines


def test_twenty_meetings_show_fifteen_and_overflow():
    items = tuple(timed(f"M{i}", at(8, i), at(8, i + 1)) for i in range(20))
    body = sm.format_summary(MON, DayView(items, ()), None, 30, None)[1].splitlines()
    assert body[0] == "Reuniones (20):"
    assert body[16] == "+5 más"
    assert len([line for line in body if line.startswith("08:")]) == 15


def test_all_day_overflow_and_vip_overflow():
    view = DayView(timed=(), all_day=tuple(all_day(f"A{i}") for i in range(7)))
    vip = sm.VipPending(7, tuple((f"S{i}", f"T{i}") for i in range(5)))
    lines = sm.format_summary(MON, view, None, 30, vip)[1].splitlines()
    assert lines.count("+2 más") == 2
    assert sum(1 for line in lines if line.startswith("Todo el día:")) == 5
    assert "Correo VIP pendiente (7):" in lines
    assert "S4 — T4" in lines


def test_long_lines_are_cut_at_100_chars():
    view = DayView(timed=(timed("x" * 300, at(9), at(10)),), all_day=())
    line = sm.format_summary(MON, view, None, 30, None)[1].splitlines()[1]
    assert len(line) == 100
    assert line.endswith("…")


def test_four_byte_characters_stay_within_the_byte_budget():
    items = tuple(timed("\U0001f600" * 100, at(8, i), at(8, i + 1)) for i in range(20))
    vip = sm.VipPending(5, tuple(("\U0001f600" * 50, "\U0001f600" * 50) for _ in range(5)))
    _, body = sm.format_summary(MON, DayView(items, ()), None, 30, vip)
    assert len(body.encode()) <= sm.BODY_MAX_BYTES
    assert "Reuniones (20):" in body
    assert "+" in body and "más" in body
