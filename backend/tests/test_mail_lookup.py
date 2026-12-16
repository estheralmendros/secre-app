"""Sender lookup (specs/phone-signals/prd4.md section 4): pure matching and formatting."""

from app.mail.lookup import BODY_MAX_BYTES, SHOWN_MAX, format_from, match_sender
from app.voice.normalize import fold


def row(name, addr, subject="Hola", received="2026-12-14T08:12:00Z", level="normal", id_=1):
    return {
        "id": id_, "from_name": name, "from_addr": addr, "subject": subject,
        "received_at": received, "level": level,
    }  # fmt: skip


def test_match_is_accent_and_case_insensitive_on_name_and_address():
    rows = [
        row("Ana López", "a@x.com"),
        row("Anabel", "b@x.com"),
        row(None, "ana@x.com"),
        row("Luis", "l@x.com"),
        row("Pepe Martínez", "p@x.com"),
    ]
    assert [r["from_addr"] for r in match_sender(rows, fold("ana"))] == ["a@x.com", "b@x.com", "ana@x.com"]
    assert [r["from_addr"] for r in match_sender(rows, fold("MARTINEZ"))] == ["p@x.com"]
    assert [r["from_addr"] for r in match_sender(rows, fold("x.com"))] == [r["from_addr"] for r in rows]
    assert match_sender(rows, fold("zzz")) == []


def test_match_keeps_order_and_tolerates_nulls():
    rows = [row(None, None), row("Ana", None, id_=2)]
    assert [r["id"] for r in match_sender(rows, "ana")] == [2]


def test_format_from_example():
    matches = [
        row("Ana López", "a@x.com", "Presupuesto Q1", "2026-12-14T08:12:00Z", "vip"),
        row("Ana López", "a@x.com", "Fotos de la cena", "2026-12-11T16:40:00Z"),
        row(None, "ana.lopez@empresa.com", "Re: acta", "2026-12-10T07:05:00Z"),
    ]
    title, body = format_from("Ana", matches)
    assert title == "Correos de «Ana» (3)"
    assert body.split("\n") == [
        "★ lun 14 09:12 · Ana López — Presupuesto Q1",
        "vie 11 17:40 · Ana López — Fotos de la cena",
        "jue 10 08:05 · ana.lopez@empresa.com — Re: acta",
    ]


def test_format_from_more_than_five_and_accented_weekdays():
    matches = [row("Ana", "a@x.com", f"s{i}", f"2026-12-{14 - i:02d}T10:00:00Z", id_=i) for i in range(7)]
    title, body = format_from("Ana", matches)
    lines = body.split("\n")
    assert title == "Correos de «Ana» (7)"
    assert len(lines) == 6 and lines[-1] == "+2 más"
    _, body = format_from(
        "a", [row("Ana", "a", "x", "2026-12-16T10:00:00Z"), row("A", "a", "x", "2026-12-12T10:00:00Z")]
    )
    assert body.startswith("mié 16 11:00") and "sáb 12 11:00" in body


def test_format_from_summer_time_and_missing_subject():
    _, body = format_from("a", [row("Ana", "a", "", "2026-07-01T10:00:00Z")])
    assert body == "mié 1 12:00 · Ana — (sin asunto)"


def test_format_from_empty():
    assert format_from("Ana", []) == ("Correo", "No hay correos de «Ana» en los últimos 14 días.")


def test_format_from_respects_byte_budget():
    matches = [row("Ana", "a@x.com", "ñ" * 5000, id_=i) for i in range(SHOWN_MAX)]
    _, body = format_from("Ana", matches)
    assert len(body.encode()) <= BODY_MAX_BYTES


def test_format_from_clips_a_long_sender_in_the_title():
    title, _ = format_from("x" * 300, [row("Ana", "a@x.com")])
    assert title == f"Correos de «{'x' * 99}…» (1)"
