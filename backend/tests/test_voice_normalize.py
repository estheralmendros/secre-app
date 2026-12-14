import pytest

from app.voice.normalize import fold, fold_pattern, normalize, original_span


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Qué tengo MAÑANA", "que tengo mañana"),
        ("¿Qué tengo mañana?", "que tengo mañana"),
        ("Pingüino ÁÉÍÓÚ", "pinguino aeiou"),
        ("Ñandú NIÑO", "ñandu niño"),
        ('¡Hola!  «amigo» "x"', "hola amigo x"),
        ("a   b\t\nc", "a b c"),
        ("  hola  ", "hola"),
        ("ana@x.com.", "ana@x.com"),
        ("a las 8:30, ok", "a las 8:30 ok"),
        ("el 18/12!", "el 18/12"),
        ("factura-luz", "factura-luz"),
        ("hola ... mundo", "hola mundo"),
        ("Straße", "strasse"),
        ("", ""),
        ("   ", ""),
        ("¿?!¡ ...", ""),
        ("ñandu", "ñandu"),
        ("á", "a"),
    ],
)
def test_normalize_table(raw, expected):
    assert normalize(raw).text == expected
    assert fold(raw) == expected


def test_origin_has_one_entry_per_char_and_points_into_source():
    n = normalize("¿Qué tengo?")
    assert n.source == "¿Qué tengo?"
    assert len(n.origin) == len(n.text)
    assert [n.source[i].lower() for i in n.origin[:1]] == ["q"]


def test_original_span_keeps_case_and_accents():
    n = normalize("Busca Martínez.")
    start = n.text.index("martinez")
    assert original_span(n, start, start + len("martinez")) == "Martínez"
    assert original_span(n, start, len(n.text)) == "Martínez"


def test_original_span_strips_edges_and_handles_empty():
    n = normalize("busca  «Ana López»")
    assert original_span(n, 6, len(n.text)) == "Ana López"
    assert original_span(n, 3, 3) == ""


def test_expanding_char_maps_every_output_char_to_same_origin():
    n = normalize("aßb")
    assert n.text == "assb"
    assert n.origin == (0, 1, 1, 2)
    assert original_span(n, 1, 3) == "ß"


def test_fold_pattern_only_strips_accents():
    assert fold_pattern(r"qué \S+ (?P<q>.+)") == r"que \S+ (?P<q>.+)"
    assert fold_pattern("Ñu\\W") == "Ñu\\W"
    assert fold_pattern("mañana") == "mañana"
