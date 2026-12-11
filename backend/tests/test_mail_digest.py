"""Pure digest formatting (specs/email-triage/prd3.md section 3)."""

from __future__ import annotations

from app.mail import digest
from app.mail.digest import BODY_MAX_BYTES, LINE_MAX_CHARS, MAX_LINES, DigestItem


def item(i=0, name="Ana", addr="ana@example.com", subject="Hola"):
    return DigestItem(name, addr, subject.format(i=i) if "{i}" in subject else subject)


def test_constants():
    assert (LINE_MAX_CHARS, BODY_MAX_BYTES, MAX_LINES) == (100, 3500, 40)


def test_three_items_three_lines_and_title():
    items = [item(subject=f"S{i}") for i in range(3)]
    title, body = digest.format_digest(items)
    assert title == "Correo del día: 3 mensajes"
    assert body.split("\n") == ["Ana — S0", "Ana — S1", "Ana — S2"]


def test_singular_titles():
    assert digest.format_digest([item()])[0] == "Correo del día: 1 mensaje"
    assert digest.format_archived_summary([item()])[0] == "Archivado esta semana: 1 correo"
    assert digest.format_archived_summary([item(), item()])[0] == "Archivado esta semana: 2 correos"


def test_from_falls_back_to_address_then_unknown_and_empty_subject():
    body = digest.format_digest(
        [DigestItem("", "x@y.example", "s"), DigestItem("", "", "s"), DigestItem("Ana", "a@b", "")]
    )[1]
    assert body.split("\n") == ["x@y.example — s", "(desconocido) — s", "Ana — (sin asunto)"]


def test_long_line_is_cut_with_ellipsis():
    (line,) = digest.format_digest([item(subject="x" * 300)])[1].split("\n")
    assert len(line) == LINE_MAX_CHARS and line.endswith("…") and line[:-1] == ("Ana — " + "x" * 300)[:99]


def test_many_items_capped_at_40_lines_plus_remainder():
    title, body = digest.format_digest([item(subject=f"s{i}") for i in range(100)])
    lines = body.split("\n")
    assert title == "Correo del día: 100 mensajes"
    assert len(lines) == MAX_LINES + 1 and lines[-1] == "+60 más"
    assert lines[0] == "Ana — s0" and lines[39] == "Ana — s39"


def test_exactly_40_has_no_remainder_line():
    body = digest.format_digest([item() for _ in range(40)])[1]
    assert len(body.split("\n")) == 40 and "más" not in body


def test_byte_budget_with_four_byte_characters():
    items = [item(name="𝔄" * 20, subject="😀" * 90) for _ in range(100)]
    _, body = digest.format_digest(items)
    assert len(body.encode()) <= BODY_MAX_BYTES
    lines = body.split("\n")
    shown = len(lines) - 1
    assert 0 < shown < 40 and lines[-1] == f"+{100 - shown} más"


def test_archived_summary_shares_the_formatting():
    items = [item(subject=f"s{i}") for i in range(50)]
    title, body = digest.format_archived_summary(items)
    assert title == "Archivado esta semana: 50 correos"
    assert body.split("\n")[-1] == "+10 más" and len(body.split("\n")) == 41
