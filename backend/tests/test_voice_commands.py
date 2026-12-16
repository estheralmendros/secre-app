from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path

import pytest

from app.rules.registry import default_registry
from app.rules.sidefile import SideFileError
from app.voice import commands as vc
from app.voice.commands import EMPTY_COMMANDS, match_command, parse_commands, suggest
from app.voice.normalize import normalize

EXAMPLE = Path(__file__).resolve().parents[2] / "rules.example" / "commands.yml"


@pytest.fixture
def reg():
    return default_registry()


def cmd_yaml(
    id="busca", pattern='"busca(?:r)? (?P<q>.+)"', examples='["busca factura", "buscar contrato"]', extra=""
):
    return (
        "commands:\n"
        f"  - id: {id}\n"
        f"    pattern: {pattern}\n"
        f"    examples: {examples}\n"
        f"{extra}"
        '    then:\n      - notify: {title: "t", body: "{{ q }}"}\n'
    )


def parse(text, reg):
    return parse_commands(text, reg)


# --- parsing -----------------------------------------------------------------------------------------


def test_empty_and_empty_list_are_valid(reg):
    assert parse("", reg) is EMPTY_COMMANDS or parse("", reg) == EMPTY_COMMANDS
    assert parse("commands: []\n", reg).commands == ()
    assert parse("# only a comment\n", reg).commands == ()


def test_shipped_example_parses_with_default_registry(reg):
    cs = parse(EXAMPLE.read_text(encoding="utf-8"), reg)
    assert [c.id for c in cs.commands] == [
        "busca",
        "que-tengo",
        "huecos",
        "proxima-reunion",
        "correos-de",
        "modo-automatico",
        "modo",
    ]
    assert cs.commands[0].groups == ("q",)
    assert cs.commands[0].then[0].name == "search.run"


SHIPPED_PHRASES = [
    ("busca factura de la luz", "busca", {"q": "factura de la luz"}),
    ("¿Qué tengo mañana?", "que-tengo", {"dia": "mañana"}),
    ("qué tengo", "que-tengo", {"dia": ""}),
    ("qué tengo el jueves", "que-tengo", {"dia": "el jueves"}),
    ("hueco libre mañana", "huecos", {"cuando": "mañana"}),
    ("huecos libres el jueves por la tarde", "huecos", {"cuando": "el jueves por la tarde"}),
    ("Próxima reunión", "proxima-reunion", {}),
    ("cuál es mi próxima reunión", "proxima-reunion", {}),
    ("correos de Ana", "correos-de", {"quien": "Ana"}),
    ("modo automático", "modo-automatico", {}),
    ("modo casa", "modo", {"modo": "casa", "hasta": ""}),
    ("modo no molestar hasta las 8", "modo", {"modo": "no molestar", "hasta": "hasta las 8"}),
    ("modo trabajo durante 2 horas", "modo", {"modo": "trabajo", "hasta": "durante 2 horas"}),
]


@pytest.mark.parametrize(("phrase", "cid", "groups"), SHIPPED_PHRASES)
def test_shipped_commands_resolve_phrases(reg, phrase, cid, groups):
    cs = parse(EXAMPLE.read_text(encoding="utf-8"), reg)
    m = match_command(cs, normalize(phrase))
    assert m is not None and m.command.id == cid
    assert dict(m.groups) == groups


def test_shipped_examples_match_their_own_command(reg):
    cs = parse(EXAMPLE.read_text(encoding="utf-8"), reg)
    for c in cs.commands:
        for ex in c.examples:
            m = match_command(cs, normalize(ex))
            assert m is not None and m.command.id == c.id, ex


def test_parsed_command_fields(reg):
    text = cmd_yaml(extra="    description: Busca cosas\n")
    cs = parse(text, reg)
    c = cs.commands[0]
    assert c.id == "busca"
    assert c.pattern == "busca(?:r)? (?P<q>.+)"
    assert c.groups == ("q",)
    assert c.examples == ("busca factura", "buscar contrato")
    assert cs.folded_examples == (
        ("busca factura", "busca", "busca factura"),
        ("buscar contrato", "busca", "buscar contrato"),
    )
    assert c.then[0].name == "notify"


def test_synthetic_rule_fields_and_shared_hash(reg):
    text = cmd_yaml(extra="    description: Busca cosas\n") + (
        "  - id: otro\n    pattern: hola\n    examples: [hola]\n"
        '    then:\n      - notify: {title: "t", body: "m"}\n'
    )
    cs = parse(text, reg)
    a, b = cs.commands
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert a.rule.id == "voice:busca"
    assert a.rule.description == "Busca cosas"
    assert b.rule.description == ""
    assert (a.rule.enabled, a.rule.dry_run, a.rule.priority, a.rule.stop) == (True, False, 0, False)
    assert a.rule.condition is None
    assert a.rule.then == a.then
    assert a.rule.source_file == "commands.yml"
    assert a.rule.source_hash == b.rule.source_hash == digest
    assert a.rule.when.name == "voice.command"
    assert a.rule.when.matches(object()) is False
    edited = parse(text.replace("Busca cosas", "Busca otras cosas"), reg)
    assert edited.commands[0].rule.source_hash != digest


def bad(reg, text, fragment, line=None):
    with pytest.raises(SideFileError) as exc:
        parse(text, reg)
    assert fragment in exc.value.args[0]
    if line is not None:
        assert exc.value.line == line
    return exc.value


def test_parse_then_is_public():
    from app.rules.model import parse_then

    assert callable(parse_then)


def test_invalid_yaml_has_line(reg):
    err = bad(reg, "commands: [\n", "invalid YAML")
    assert err.line is not None


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("- a\n", "must be a mapping"),
        ("foo: 1\n", "unknown key 'foo'"),
        ("commands: 3\n", "must be a list"),
        ("commands: [1]\n", "commands.0"),
    ],
)
def test_top_level_errors(reg, text, fragment):
    bad(reg, text, fragment)


def test_too_many_commands(reg):
    item = (
        "  - id: c{n}\n    pattern: hola\n    examples: [hola]\n"
        "    then:\n      - notify: {{title: t, body: m}}\n"
    )
    text = "commands:\n" + "".join(item.format(n=f"a{i}") for i in range(101))
    bad(reg, text, "at most 100")
    ok = "commands:\n" + "".join(item.format(n=f"a{i}") for i in range(100))
    assert len(parse(ok, reg).commands) == 100


def test_unknown_key_with_line(reg):
    bad(reg, cmd_yaml(extra="    colour: red\n"), "commands.0: unknown key 'colour'", 5)


@pytest.mark.parametrize("id_", ["Busca", "1abc", "a_b", "x" * 65])
def test_bad_id(reg, id_):
    bad(reg, cmd_yaml(id=id_), "commands.0.id")


def test_duplicate_id(reg):
    text = cmd_yaml()
    second = text.split("\n", 1)[1]
    bad(reg, text + second, "duplicate id 'busca'")


def test_missing_keys(reg):
    bad(reg, "commands:\n  - pattern: x\n", "missing required key 'id'")
    bad(reg, "commands:\n  - id: a\n", "missing required key 'pattern'")
    bad(reg, "commands:\n  - id: a\n    pattern: x\n", "missing required key 'examples'")
    bad(reg, "commands:\n  - id: a\n    pattern: x\n    examples: [x]\n", "missing required key 'then'")


def test_description_limits(reg):
    bad(reg, cmd_yaml(extra="    description: 3\n"), "commands.0.description")
    bad(reg, cmd_yaml(extra=f"    description: {'x' * 201}\n"), "at most 200")


def test_pattern_limits_and_compile(reg):
    bad(reg, cmd_yaml(pattern='""'), "commands.0.pattern")
    bad(reg, cmd_yaml(pattern=f'"{"a" * 501}"', examples='["a"]'), "at most 500")
    bad(reg, cmd_yaml(pattern='"(abc"'), "invalid regular expression")


@pytest.mark.parametrize("name", ["Q", "_q", "text", "event", "now", "rule", "context"])
def test_bad_group_names(reg, name):
    bad(reg, cmd_yaml(pattern=f'"x (?P<{name}>.+)"', examples='["x y"]'), "invalid group name")


def test_examples_limits(reg):
    bad(reg, cmd_yaml(examples="[]"), "commands.0.examples")
    bad(reg, cmd_yaml(examples="3"), "commands.0.examples")
    many = "[" + ", ".join(f'"busca {i}"' for i in range(11)) + "]"
    bad(reg, cmd_yaml(examples=many), "1 to 10")
    bad(reg, cmd_yaml(examples="[3]"), "commands.0.examples.0")
    bad(reg, cmd_yaml(examples=f'["busca {"x" * 200}"]'), "at most 200")


def test_example_must_match_own_pattern(reg):
    err = bad(reg, cmd_yaml(examples='["busca factura", "hola"]'), "el ejemplo «hola» no encaja")
    assert "commands.0.examples.1" in err.args[0]
    assert err.line == 4


def test_example_matches_after_normalization(reg):
    cs = parse(cmd_yaml(examples='["¿Buscar CONTRATO?"]'), reg)
    assert cs.commands[0].id == "busca"


def test_pattern_accents_stripped_and_case_insensitive(reg):
    cs = parse(cmd_yaml(pattern='"qué tengo (?P<d>mañana|hoy)"', examples='["que tengo mañana"]'), reg)
    n = normalize("¿Qué TENGO Mañana?")
    assert match_command(cs, n).groups == {"d": "Mañana"}


def test_unknown_action_invalidates_file(reg):
    text = cmd_yaml().replace("notify:", "nope.action:")
    err = bad(reg, text, "commands.0.then.0.nope.action: unknown action 'nope.action'")
    assert err.line is not None


def test_then_errors_prefixed(reg):
    text = cmd_yaml().replace('then:\n      - notify: {title: "t", body: "{{ q }}"}', "then: []")
    bad(reg, text, "commands.0.then: 'then' must be a non-empty list")


def test_invalid_template_in_then(reg):
    bad(reg, cmd_yaml().replace("{{ q }}", "{{ q"), "commands.0.then.0.notify")


# --- matching ----------------------------------------------------------------------------------------

TWO = """\
commands:
  - id: general
    pattern: "busca .+"
    examples: ["busca algo"]
    then:
      - notify: {title: t, body: m}
  - id: busca
    pattern: "busca (?P<q>.+)"
    examples: ["busca factura"]
    then:
      - notify: {title: t, body: m}
  - id: agenda
    pattern: "(?:que|qué) tengo (?P<dia>hoy|mañana)(?: por la (?P<parte>tarde|mañana))?"
    examples: ["qué tengo mañana", "que tengo hoy"]
    then:
      - notify: {title: t, body: m}
"""


def test_order_wins_over_specificity(reg):
    cs = parse(TWO, reg)
    assert match_command(cs, normalize("busca factura")).command.id == "general"


def test_full_match_not_search(reg):
    cs = parse(cmd_yaml(), reg)
    assert match_command(cs, normalize("no busques nada")) is None
    assert match_command(cs, normalize("por favor busca algo")) is None


def test_groups_keep_original_case_and_accents(reg):
    cs = parse(cmd_yaml(), reg)
    m = match_command(cs, normalize("Busca Martínez López."))
    assert m.groups == {"q": "Martínez López"}


def test_non_participating_group_is_empty(reg):
    cs = parse(TWO, reg)
    m = match_command(cs, normalize("¿Qué tengo MAÑANA?"))
    assert m.command.id == "agenda"
    assert m.groups == {"dia": "MAÑANA", "parte": ""}


def test_no_match_returns_none(reg):
    assert match_command(parse(TWO, reg), normalize("hola")) is None
    assert match_command(EMPTY_COMMANDS, normalize("hola")) is None


CATASTROPHIC = """\
commands:
  - id: malo
    pattern: "(?:a|aa)+c"
    examples: ["ac"]
    then:
      - notify: {title: t, body: m}
  - id: bueno
    pattern: "a+b"
    examples: ["ab"]
    then:
      - notify: {title: t, body: m}
"""


def test_catastrophic_pattern_times_out_and_next_matches(reg, monkeypatch, caplog):
    cs = parse(CATASTROPHIC, reg)
    monkeypatch.setattr(vc, "MATCH_TIMEOUT_S", 0.05)
    n = normalize("a" * 40 + "b")
    t0 = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="app.voice.commands"):
        m = match_command(cs, n)
    assert time.monotonic() - t0 < 1.0
    assert m.command.id == "bueno"
    assert any("command=malo" in r.getMessage() for r in caplog.records)


def test_total_budget_skips_remaining(reg, caplog):
    cs = parse(TWO, reg)
    ticks = iter([0.0, 0.1, 0.6, 0.7, 0.8, 0.9])
    with caplog.at_level(logging.WARNING, logger="app.voice.commands"):
        m = match_command(cs, normalize("¿Qué tengo mañana?"), monotonic=lambda: next(ticks))
    assert m is None
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs == ["match budget exhausted after general"]


def test_timeout_is_capped_by_budget_left(reg, monkeypatch):
    cs = parse(cmd_yaml(), reg)
    seen = {}
    real = cs.commands[0].compiled

    class Spy:
        def fullmatch(self, text, timeout, concurrent):
            seen["t"] = timeout
            seen["c"] = concurrent
            return real.fullmatch(text)

    object.__setattr__(cs.commands[0], "compiled", Spy())
    ticks = iter([0.0, 0.46])
    match_command(cs, normalize("busca x"), monotonic=lambda: next(ticks))
    assert seen["t"] == pytest.approx(0.04)
    assert seen["c"] is True


# --- suggestions -------------------------------------------------------------------------------------


def test_suggest_close_phrase(reg):
    cs = parse(TWO, reg)
    assert suggest(cs, normalize("ke tengo manana")) == ("qué tengo mañana",)


def test_suggest_unrelated_nothing(reg):
    assert suggest(parse(TWO, reg), normalize("zzzzzzzzzzzz xxxxxxxx")) == ()
    assert suggest(parse(TWO, reg), normalize("")) == ()
    assert suggest(EMPTY_COMMANDS, normalize("hola")) == ()


def test_suggest_best_per_command_max_three_highest_first(reg):
    items = "".join(
        f"  - id: c{i}\n    pattern: \"que tengo{' x' * i}\"\n    examples: [\"que tengo{' x' * i}\"]\n"
        "    then:\n      - notify: {title: t, body: m}\n"
        for i in range(5)
    )
    cs = parse("commands:\n" + items, reg)
    out = suggest(cs, normalize("que tengo x"))
    assert len(out) == 3
    assert out[0] == "que tengo x"


def test_suggest_perf_smoke(reg):
    items = []
    for c in range(100):
        examples = ", ".join(f'"frase numero {c} variante {j} ' + "palabra " * 20 + '"' for j in range(10))
        items.append(
            f'  - id: c{c}\n    pattern: "frase numero .*"\n    examples: [{examples}]\n'
            "    then:\n      - notify: {title: t, body: m}\n"
        )
    cs = parse("commands:\n" + "".join(items), reg)
    assert len(cs.folded_examples) == 1000
    n = normalize("frase numero " + "palabra " * 80)
    assert len(n.text) > 500
    t0 = time.monotonic()
    out = suggest(cs, n)
    assert time.monotonic() - t0 < 1.0
    assert len(out) <= 3
