from __future__ import annotations

import io

import pytest
from ruamel.yaml import YAML

from app.rules import conditions
from app.rules.conditions import _MISSING, ConditionError, compile_condition, resolve_path
from app.rules.model import RuleError
from tests.rules_helpers import REG, ctx, event, madrid


def cond(yaml_text, reg=REG):
    node = YAML(typ="rt").load(io.StringIO(yaml_text))
    return compile_condition(node, reg, "if")


def check(yaml_text, ev=None, c=None):
    return cond(yaml_text)(ev or event(), c or ctx())


def test_all_any_not():
    ev = event(a="x", b="y")
    assert check("{all: [{a: {contains_any: [x]}}, {b: {contains_any: [y]}}]}", ev)
    assert not check("{all: [{a: {contains_any: [x]}}, {b: {contains_any: [z]}}]}", ev)
    assert check("{any: [{a: {contains_any: [z]}}, {b: {contains_any: [y]}}]}", ev)
    assert not check("{any: [{a: {contains_any: [z]}}]}", ev)
    assert check("{not: {a: {contains_any: [z]}}}", ev)


def test_in_list_casefolded():
    c = ctx(lists={"vip": {"ana@x.com"}})
    assert check("{from: {in_list: vip}}", event(**{"from": "ANA@x.com"}), c)
    assert not check("{from: {in_list: vip}}", event(**{"from": "bob@x.com"}), c)
    assert not check("{from: {in_list: other}}", event(**{"from": "ana@x.com"}), c)


def test_matches_search_and_flags():
    assert check('{subject: {matches: "(?i)urgente|hoy"}}', event(subject="Es URGENTE"))
    assert not check("{subject: {matches: 'urgente'}}", event(subject="Es URGENTE"))


def test_matches_only_first_4096_chars():
    text = "a" * 4096 + "needle"
    assert not check("{body: {matches: needle}}", event(body=text))
    assert check("{body: {matches: needle}}", event(body="needle" + text))


def test_contains_any_casefold():
    assert check("{subject: {contains_any: [FACTURA, pedido]}}", event(subject="Tu Factura"))


def test_paths_nested_and_list_index():
    ev = event(headers={"list_id": "news"}, to=["a@x", "b@x"], location={"name": "Casa"})
    assert check("{headers.list_id: {contains_any: [news]}}", ev)
    assert check("{to.1: {contains_any: ['b@']}}", ev)
    assert check("{location.name: {matches: '^Casa$'}}", ev)


def test_missing_and_null_are_false_and_not_true():
    ev = event(a=None)
    assert not check("{a: {contains_any: [x]}}", ev)
    assert not check("{a.b.c: {contains_any: [x]}}", ev)
    assert not check("{to.5: {contains_any: [x]}}", event(to=["x"]))
    assert check("{not: {missing: {contains_any: [x]}}}", ev)


def test_value_conversion():
    ev = event(n=42, flag=True, tags=["a", 7], obj={"k": "v"}, items=[{"k": "v"}])
    assert check("{n: {matches: '^42$'}}", ev)
    assert check("{flag: {contains_any: ['true']}}", ev)
    assert check("{tags: {matches: '^7$'}}", ev)  # any element
    assert not check("{obj: {contains_any: [v]}}", ev)  # mappings never match
    assert not check("{items: {contains_any: [v]}}", ev)


def test_time_between_edges():
    expr = '{time: {between: ["09:00", "17:00"]}}'
    assert check(expr, c=ctx(madrid(2026, 12, 9, 9, 0)))
    assert check(expr, c=ctx(madrid(2026, 12, 9, 16, 59)))
    assert not check(expr, c=ctx(madrid(2026, 12, 9, 17, 0)))
    assert not check(expr, c=ctx(madrid(2026, 12, 9, 8, 59)))


def test_day_names_and_ranges():
    # 2026-12-09 is a Wednesday
    wed = ctx(madrid(2026, 12, 9, 12, 0))
    assert check("{day: {in: [wed]}}", c=wed)
    assert check("{day: {in: ['mon..fri']}}", c=wed)
    assert not check("{day: {in: [sat, sun]}}", c=wed)
    assert check("{day: {in: ['sat..mon', wed]}}", c=ctx(madrid(2026, 12, 7, 12, 0)))  # Monday via wrap


def test_day_uses_madrid_not_utc():
    # 23:30 UTC Tuesday == 00:30 Wednesday in Madrid
    from datetime import UTC, datetime

    now = datetime(2026, 12, 8, 23, 30, tzinfo=UTC)
    assert check("{day: {in: [wed]}}", c=ctx(now))


def test_registered_condition_key_receives_context():
    from app.rules.registry import default_registry

    reg = default_registry()
    reg.register_condition_key("mode", lambda arg: lambda c: c.extras.get("mode") == arg["is"])
    p = cond("{mode: {is: quiet}}", reg)
    assert p(event(), ctx(extras={"mode": "quiet"}))
    assert not p(event(), ctx(extras={"mode": None}))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{a: {contains_any: [x]}, b: {contains_any: [y]}}", "exactly one key"),
        ("{}", "exactly one key"),
        ("[1]", "exactly one key"),
        ("{all: []}", "non-empty"),
        ("{any: x}", "non-empty"),
        ("{a: {contains_any: [x], matches: y}}", "exactly one operator"),
        ("{a: 5}", "exactly one operator"),
        ("{a: {equal: x}}", "unknown operator 'equal'"),
        ("{a: {matches: '('}}", "invalid regular expression"),
        ("{a: {matches: 5}}", "regular expression"),
        ("{a: {contains_any: []}}", "contains_any"),
        ("{a: {in_list: 'Bad Name'}}", "in_list"),
        ("{time: {between: ['09:00', '09:00']}}", "differ"),
        ("{time: {between: ['9:00', '10:00']}}", "invalid time"),
        ("{day: {in: [funday]}}", "invalid day"),
        ("{a..b: {contains_any: [x]}}", "invalid field path"),
    ],
)
def test_invalid_conditions(text, message):
    with pytest.raises(RuleError, match=message) as exc:
        cond(text)
    assert exc.value.line == 1


def test_regex_too_long():
    with pytest.raises(RuleError, match="longer than 500"):
        cond("{a: {matches: '" + "a" * 501 + "'}}")


def test_error_line_is_reported_for_nested_nodes():
    with pytest.raises(RuleError) as exc:
        cond("all:\n  - a: {contains_any: [x]}\n  - b: {equal: y}\n")
    assert exc.value.line == 3


def test_regex_timeout_is_translated_with_path(monkeypatch):
    monkeypatch.setattr(conditions, "MATCH_TIMEOUT_S", 0.01)
    p = cond("{headers.subject: {matches: '^(a|aa)+$'}}")
    with pytest.raises(ConditionError) as exc:
        p(event(headers={"subject": "a" * 60 + "b"}), ctx())
    assert str(exc.value) == "regex timeout (10 ms) on headers.subject"
    assert exc.value.timeout is True
    assert exc.value.path == "headers.subject"


def test_condition_error_defaults():
    e = ConditionError("m")
    assert (e.path, e.timeout, str(e)) == (None, False, "m")


def test_unicode_digit_list_index_is_a_missing_value_not_a_crash():
    assert resolve_path({"a": ["x"]}, ("a", "\u00b2")) is _MISSING
