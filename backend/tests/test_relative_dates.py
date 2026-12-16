import datetime as dt

import pytest

from app.relative_dates import (
    DateParseError,
    DayRef,
    check_range,
    day_label,
    parse_day,
    parse_until,
)
from app.timeutil import MADRID

MON = dt.date(2026, 12, 14)


def d(day, month=12, year=2026):
    return dt.date(year, month, day)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, DayRef(d(14), None)),
        ("", DayRef(d(14), None)),
        ("hoy", DayRef(d(14), None)),
        ("Hoy", DayRef(d(14), None)),
        ("mañana", DayRef(d(15), None)),
        ("MAÑANA", DayRef(d(15), None)),
        ("para mañana", DayRef(d(15), None)),
        ("pasado mañana", DayRef(d(16), None)),
        ("pasado manana", DayRef(d(16), None)),
        ("jueves", DayRef(d(17), None)),
        ("el jueves", DayRef(d(17), None)),
        ("para el jueves", DayRef(d(17), None)),
        ("el miércoles", DayRef(d(16), None)),
        ("el sábado", DayRef(d(19), None)),
        ("el domingo", DayRef(d(20), None)),
        ("el lunes", DayRef(d(14), None)),
        ("el lunes que viene", DayRef(d(21), None)),
        ("el lunes de la semana que viene", DayRef(d(21), None)),
        ("el jueves que viene", DayRef(d(17), None)),
        ("18/12", DayRef(d(18), None)),
        ("el 18/12", DayRef(d(18), None)),
        ("18/12/2026", DayRef(d(18), None)),
        ("5/1", DayRef(d(5, 1, 2027), None)),
        ("14/12", DayRef(d(14), None)),
        ("13/12", DayRef(d(13, 12, 2027), None)),
        ("2026-12-18", DayRef(d(18), None)),
        ("18 de diciembre", DayRef(d(18), None)),
        ("el 18 de Diciembre", DayRef(d(18), None)),
        ("18 de diciembre de 2026", DayRef(d(18), None)),
        ("1 de marzo", DayRef(d(1, 3, 2027), None)),
        ("el 1 de marzo", DayRef(d(1, 3, 2027), None)),
        ("14 de diciembre", DayRef(d(14), None)),
        ("13 de diciembre", DayRef(d(13, 12, 2027), None)),
        ("5 de enero", DayRef(d(5, 1, 2027), None)),
        ("1 de septiembre", DayRef(d(1, 9, 2027), None)),
        ("1 de setiembre", DayRef(d(1, 9, 2027), None)),
        ("18 de diciembre por la tarde", DayRef(d(18), "tarde")),
        ("mañana por la mañana", DayRef(d(15), "mañana")),
        ("mañana por la tarde", DayRef(d(15), "tarde")),
        ("el jueves por la noche", DayRef(d(17), "noche")),
        ("hoy por la tarde", DayRef(d(14), "tarde")),
        ("18/12 por la mañana", DayRef(d(18), "mañana")),
    ],
)
def test_parse_day(text, expected):
    assert parse_day(text, MON) == expected


@pytest.mark.parametrize(
    "text",
    [
        "31/02",
        "ayer",
        "el 18",
        "foo",
        "el",
        "32/12",
        "2026-02-30",
        "31 de febrero",
        "1 de foo",
        "de marzo",
        "0 de marzo",
    ],
)
def test_parse_day_errors(text):
    with pytest.raises(DateParseError) as exc:
        parse_day(text, MON)
    assert exc.value.text == text
    assert str(exc.value) == (
        f"No entiendo la fecha «{text}». Prueba con «hoy», «mañana», «el jueves» o «18/12»."
    )


def test_leap_day_month_name_rollover():
    assert parse_day("29 de febrero", dt.date(2027, 3, 1)) == DayRef(dt.date(2028, 2, 29), None)


def test_month_name_out_of_range_message():
    day = parse_day("el 1 de marzo", MON).day
    with pytest.raises(DateParseError) as exc:
        check_range(day, MON, 28)
    assert str(exc.value) == "Solo puedo mirar desde hoy hasta el 11/01."


def test_leap_day_rollover():
    assert parse_day("29/02", dt.date(2027, 3, 1)) == DayRef(dt.date(2028, 2, 29), None)


def test_check_range():
    check_range(MON, MON, 29)
    check_range(MON + dt.timedelta(days=29), MON, 29)
    with pytest.raises(DateParseError) as exc:
        check_range(MON + dt.timedelta(days=30), MON, 29)
    assert str(exc.value) == "Solo puedo mirar desde hoy hasta el 12/01."
    with pytest.raises(DateParseError):
        check_range(MON - dt.timedelta(days=1), MON, 29)


def test_day_label():
    assert day_label(MON, MON) == "hoy"
    assert day_label(d(15), MON) == "mañana"
    assert day_label(d(17), MON) == "el jueves 17"
    assert day_label(d(20), MON) == "el domingo 20"
    assert day_label(d(19), MON) == "el sábado 19"


def now_at(h, m=0, day=(2026, 12, 14)):
    return dt.datetime(*day, h, m, tzinfo=MADRID).astimezone(dt.UTC)


def madrid(result, y=2026, mo=12, d_=14, h=0, m=0):
    assert result.tzinfo is not None
    assert result.utcoffset() == dt.timedelta(0)
    return result == dt.datetime(y, mo, d_, h, m, tzinfo=MADRID)


@pytest.mark.parametrize(
    ("text", "now", "expected"),
    [
        ("hasta las 8", now_at(15), (2026, 12, 14, 20, 0)),
        ("hasta las 8:30", now_at(15), (2026, 12, 14, 20, 30)),
        ("hasta las 8", now_at(22), (2026, 12, 15, 8, 0)),
        ("hasta las 8", now_at(5), (2026, 12, 14, 8, 0)),
        ("hasta las 20", now_at(15), (2026, 12, 14, 20, 0)),
        ("hasta las 20", now_at(21), (2026, 12, 15, 20, 0)),
        ("hasta las 0:30", now_at(15), (2026, 12, 15, 0, 30)),
        ("hasta las 12", now_at(15), (2026, 12, 15, 0, 0)),
        ("hasta las 12", now_at(10), (2026, 12, 14, 12, 0)),
        ("hasta las 8 de la mañana", now_at(15), (2026, 12, 15, 8, 0)),
        ("hasta las 8 de la tarde", now_at(15), (2026, 12, 14, 20, 0)),
        ("hasta las 8 de la noche", now_at(21), (2026, 12, 15, 20, 0)),
        ("hasta las 12 de la noche", now_at(15), (2026, 12, 15, 0, 0)),
        ("hasta las 12 de la tarde", now_at(10), (2026, 12, 14, 12, 0)),
        ("hasta mañana", now_at(15), (2026, 12, 15, 8, 0)),
        ("Hasta las 8", now_at(15), (2026, 12, 14, 20, 0)),
    ],
)
def test_parse_until_clock(text, now, expected):
    assert madrid(parse_until(text, now), *expected)


@pytest.mark.parametrize(
    ("text", "delta"),
    [
        ("durante 2 horas", dt.timedelta(hours=2)),
        ("durante una hora", dt.timedelta(hours=1)),
        ("durante 1 hora", dt.timedelta(hours=1)),
        ("durante 30 minutos", dt.timedelta(minutes=30)),
        ("durante 5 min", dt.timedelta(minutes=5)),
        ("durante media hora", dt.timedelta(minutes=30)),
        ("durante tres horas", dt.timedelta(hours=3)),
        ("durante dos horas", dt.timedelta(hours=2)),
        ("durante 72 horas", dt.timedelta(hours=72)),
        ("durante 1 minuto", dt.timedelta(minutes=1)),
    ],
)
def test_parse_until_duration(text, delta):
    now = now_at(15)
    assert parse_until(text, now) == now + delta


def test_parse_until_dst_spring_night():
    # Madrid 2026-03-29: 02:00 -> 03:00; the night is one hour shorter.
    now = dt.datetime(2026, 3, 28, 22, 0, tzinfo=MADRID).astimezone(dt.UTC)
    assert parse_until("hasta las 8", now) == dt.datetime(2026, 3, 29, 6, 0, tzinfo=dt.UTC)  # 08:00 CEST
    assert parse_until("hasta las 8", now) - now == dt.timedelta(hours=9)


def test_parse_until_dst_autumn_night():
    # Madrid 2026-10-25: 03:00 -> 02:00; the night is one hour longer.
    now = dt.datetime(2026, 10, 24, 22, 0, tzinfo=MADRID).astimezone(dt.UTC)
    assert parse_until("hasta las 8", now) == dt.datetime(2026, 10, 25, 7, 0, tzinfo=dt.UTC)  # 08:00 CET
    assert parse_until("hasta las 8", now) - now == dt.timedelta(hours=11)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hasta",
        "hasta las 25",
        "hasta las 8:75",
        "hasta las 13 de la tarde",
        "durante 0 minutos",
        "durante 73 horas",
        "durante 4321 minutos",
        "durante muchas horas",
        "durante 99999999999 horas",
        "durante 99999999999 minutos",
        "durante media minuto",
        "foo",
    ],
)
def test_parse_until_errors(text):
    with pytest.raises(DateParseError) as exc:
        parse_until(text, now_at(15))
    assert str(exc.value) == f"No entiendo «{text}». Prueba con «hasta las 8» o «durante 2 horas»."
