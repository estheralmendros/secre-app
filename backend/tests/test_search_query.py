"""query.py: user text -> safe FTS5 MATCH expression."""

from __future__ import annotations

import random
import sqlite3

import pytest

from app.search import SEARCH_MIGRATIONS_DIR
from app.search.query import MAX_QUERY_CHARS, ParsedQuery, QueryError, parse_query


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("reunion presupuesto", '("reunion"* AND "presupuesto"*)'),
        ('"acta de la reunion" 2026', '("acta de la reunion" AND "2026"*)'),
        ("caldera -factura", '("caldera"*) NOT ("factura"*)'),
        ('a"b OR c*', '("a" AND "b OR c*")'),
        ("NEAR(x y)", '("NEAR(x" AND "y)")'),
        ("acta de la reunion", '("acta"* AND "de" AND "la" AND "reunion"*)'),
        ("e-mail", '("e-mail"*)'),
    ],
)
def test_examples(text, match):
    assert parse_query(text).match == match


def test_parsed_fields():
    p = parse_query('caldera "acta de" -factura -"mes pasado" +extra')
    assert isinstance(p, ParsedQuery)
    assert p.include == ("caldera", "acta de", "extra")
    assert p.exclude == ("factura", "mes pasado")
    assert p.match == '("caldera"* AND "acta de" AND "extra"*) NOT ("factura"* OR "mes pasado")'


def test_typographic_quotes_and_unterminated():
    assert parse_query("“acta de” x").match == '("acta de" AND "x")'
    assert parse_query('"acta de la').match == '("acta de la")'


def test_symbol_only_terms_dropped_and_quotes_doubled():
    assert parse_query("&& -- caldera").match == '("caldera"*)'
    assert parse_query('a"b""c d"').include[0] == "a"


def test_prefix_not_applied_to_short_last_token():
    assert parse_query("de").match == '("de")'
    assert parse_query("ab-cdef").match == '("ab-cdef"*)'
    assert parse_query("abcdef-gh").match == '("abcdef-gh")'


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "Escribe al menos una palabra para buscar."),
        ("   ", "Escribe al menos una palabra para buscar."),
        ("&& ++", "Escribe al menos una palabra para buscar."),
        ("-factura", "La búsqueda necesita al menos una palabra que no esté excluida."),
        ("x" * (MAX_QUERY_CHARS + 1), "La búsqueda es demasiado larga (máximo 200 caracteres)."),
        (" ".join(["ab"] * 13), "Demasiadas palabras en la búsqueda (máximo 12)."),
        (" ".join(["ab"] * 12 + ["-cd"]), "Demasiadas palabras en la búsqueda (máximo 12)."),
    ],
)
def test_errors(text, message):
    with pytest.raises(QueryError) as ei:
        parse_query(text)
    assert str(ei.value) == message


def test_twelve_terms_ok():
    assert parse_query(" ".join(["ab"] * 12)).match.count("AND") == 11


def test_random_strings_accepted_by_fts5():
    conn = sqlite3.connect(":memory:")
    ddl = (SEARCH_MIGRATIONS_DIR / "0001_search.sql").read_text(encoding="utf-8")
    conn.executescript(ddl)
    rng = random.Random(1234)
    alphabet = "".join(chr(c) for c in range(32, 127)) + '""""-*:^()' + "áéíóúñüÁÉÍÓÚÑ“”" + "  ANDORNOTNEAR"
    ok = 0
    for _ in range(500):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
        try:
            parsed = parse_query(s)
        except QueryError:
            continue
        conn.execute("SELECT rowid FROM docs_fts WHERE docs_fts MATCH ?", (parsed.match,)).fetchall()
        ok += 1
    assert ok > 100
