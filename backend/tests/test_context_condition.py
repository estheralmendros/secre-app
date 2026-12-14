"""Condition key ``context`` (specs/phone-signals/prd2.md section 1.1)."""

import pytest

from app.rules.model import RuleError
from tests.rules_helpers import REG, ctx, event, rule


def make(expr: str):
    return rule(if_=f"  context: {expr}")


def run(r, extras):
    return r.condition(event(), ctx(extras=extras))


def vars_(mode=None, location=None, network=None):
    return {"context": {"mode": mode, "location": location, "network": network}}


def test_single_value_matches():
    r = make("{mode: casa}")
    assert run(r, vars_(mode="casa")) is True
    assert run(r, vars_(mode="trabajo")) is False
    assert run(r, vars_()) is False


def test_list_matches_any():
    r = make("{mode: [casa, trabajo]}")
    assert run(r, vars_(mode="trabajo")) is True
    assert run(r, vars_(mode="otro")) is False


def test_null_matches_unknown_only():
    r = make("{network: null}")
    assert run(r, vars_()) is True
    assert run(r, vars_(network="casa")) is False
    assert run(make("{network: [casa, null]}"), vars_()) is True


def test_keys_are_anded():
    r = make("{mode: casa, network: casa}")
    assert run(r, vars_(mode="casa", network="casa")) is True
    assert run(r, vars_(mode="casa", network="otra")) is False


def test_provider_missing_or_none_is_false():
    r = make("{mode: casa}")
    assert run(r, {}) is False
    assert run(r, {"context": None}) is False
    assert run(make("{mode: null}"), {"context": None}) is False


@pytest.mark.parametrize(
    "expr",
    [
        "{}",
        "{foo: casa}",
        "{mode: Casa}",
        "{mode: 3}",
        "{mode: []}",
        "{mode: [casa, 3]}",
        "{mode: [casa, Bad Name]}",
        "casa",
        "[mode]",
    ],
)
def test_invalid_condition_is_a_rule_error(expr):
    with pytest.raises(RuleError):
        make(expr)


def test_registered_in_default_registry():
    assert REG.get_condition_key("context") is not None
