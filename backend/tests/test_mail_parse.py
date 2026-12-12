"""parse_message: .eml fixtures in tests/mail_fixtures/ (header/text split like the IMAP fetch does)."""

import datetime as dt
from pathlib import Path

from app.mail import parse
from app.mail.parse import ParsedEmail, parse_message

FIXTURES = Path(__file__).parent / "mail_fixtures"
WHEN = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)


def load(name: str, *, text_limit: int | None = None) -> ParsedEmail:
    raw = (FIXTURES / name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    header, _, text = raw.partition(b"\r\n\r\n")
    if text_limit is not None:
        text = text[:text_limit]
    return parse_message(header + b"\r\n\r\n", text, WHEN)


def test_plain_message():
    m = load("plain.eml")
    assert m.message_id == "<abc123@example.com>"
    assert m.from_addr == "ana@example.com"
    assert m.from_name == "Ana Garcia"
    assert m.from_domain == "example.com"
    assert m.subject == "Hola mundo"
    assert m.received_at == WHEN
    assert m.headers == {
        "to": "me@example.org",
        "list_id": "<list.example.com>",
        "list_unsubscribe": None,
        "precedence": "Bulk",
    }
    assert m.excerpt == "Primer parrafo. Segundo parrafo."


def test_multipart_alternative_prefers_plain():
    assert load("alternative.eml").excerpt == "Texto plano"


def test_html_only_is_stripped():
    m = load("html_only.eml")
    assert m.excerpt == "Hola & bienvenido éxito Segundo"
    for bad in ("<", "secret", "color", "&amp;", "&nbsp;"):
        assert bad not in m.excerpt


def test_rfc2047_subject_and_name():
    m = load("encoded.eml")
    assert m.subject == "Reunión ágil"
    assert m.from_name == "José Núñez"
    assert m.from_addr == "jose@example.com"


def test_latin1_body():
    assert load("latin1.eml").excerpt == "Café mañana"


def test_quoted_printable_body():
    assert load("quoted_printable.eml").excerpt == "Café con leche"


def test_body_truncated_mid_boundary():
    m = load("truncated.eml")
    assert m.subject == "Cortado"
    assert m.excerpt.startswith("Antes del corte")


def test_garbage_bytes_give_empty_fields():
    raw = (FIXTURES / "garbage.eml").read_bytes()
    m = parse_message(raw, b"", WHEN)
    assert m.message_id is None
    assert m.from_addr == ""
    assert m.from_name == ""
    assert m.subject == ""
    assert m.excerpt == ""
    assert m.from_domain == ""
    assert m.received_at == WHEN


def test_empty_input():
    m = parse_message(b"", b"", WHEN)
    assert (m.from_addr, m.subject, m.excerpt, m.message_id) == ("", "", "", None)
    assert m.headers == {"to": None, "list_id": None, "list_unsubscribe": None, "precedence": None}


def test_excerpt_is_capped_with_ellipsis():
    body = b"palabra " * 200
    m = parse_message(b"From: a@b.c\r\nSubject: x\r\n\r\n", body, WHEN)
    assert len(m.excerpt) == parse.EXCERPT_MAX_CHARS
    assert m.excerpt.endswith("…")
    exact = parse_message(b"From: a@b.c\r\n\r\n", b"x" * 300, WHEN)
    assert exact.excerpt == "x" * 300


def test_field_truncation():
    header = (
        b'From: "'
        + b"n" * 300
        + b'" <a@b.c>\r\nSubject: '
        + b"s" * 600
        + b"\r\nMessage-ID: <"
        + b"i" * 600
        + b">\r\nTo: "
        + b"t" * 400
        + b"\r\n\r\n"
    )
    m = parse_message(header, b"", WHEN)
    assert len(m.from_name) == 200
    assert len(m.subject) == 500
    assert len(m.message_id) == 500
    assert len(m.headers["to"]) == 256


def test_bad_charset_falls_back_to_utf8():
    header = b"From: a@b.c\r\nContent-Type: text/plain; charset=x-nonsense\r\n\r\n"
    assert parse_message(header, "caña".encode(), WHEN).excerpt == "caña"


def test_attachment_text_is_skipped():
    header = b'From: a@b.c\r\nContent-Type: multipart/mixed; boundary="B"\r\n\r\n'
    text = (
        b"--B\r\nContent-Type: text/plain\r\nContent-Disposition: attachment; filename=a.txt\r\n\r\n"
        b"ADJUNTO\r\n"
        b"--B\r\nContent-Type: text/plain\r\n\r\nCUERPO\r\n--B--\r\n"
    )
    assert parse_message(header, text, WHEN).excerpt == "CUERPO"


def test_unparseable_from():
    m = parse_message(b"From: not an address\r\n\r\n", b"", WHEN)
    assert m.from_addr == ""
    assert m.from_domain == ""


def test_raw_8bit_headers_become_valid_text():
    """SMTPUTF8 mail: unencoded UTF-8 (or stray Latin-1) bytes in headers must not leave surrogates."""
    header = (
        "From: José Núñez <jose@example.com>\r\nSubject: Reunión\r\nTo: yo@example.com\r\n".encode()
        + b"List-Id: Caf\xe9 <cafe.example.com>\r\n\r\n"
    )
    m = parse_message(header, b"Hola", WHEN)
    assert m.subject == "Reunión"
    assert m.from_name == "José Núñez"
    assert m.headers["list_id"] == "Caf� <cafe.example.com>"
    for value in (m.subject, m.from_name, *(v for v in m.headers.values() if v)):
        value.encode("utf-8")  # no surrogates: SQLite and JSON can store it


def test_html_entities_are_decoded_exactly_once():
    header = (
        b"From: a@b.com\r\nSubject: x\r\nMIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
    )
    m = parse_message(header, b"<p>&amp;lt;b&amp;gt; y &amp;amp; z</p>", WHEN)
    assert m.excerpt == "&lt;b&gt; y &amp; z"
