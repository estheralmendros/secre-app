"""parse_context_config: every validation rule of prd.md section 2, with 1-based lines."""

import datetime as dt
from pathlib import Path

import pytest

from app.context.config import EMPTY_CONTEXT_CONFIG, UNKNOWN_NETWORK, parse_context_config
from app.rules.sidefile import SideFileError

EXAMPLE = Path(__file__).resolve().parents[2] / "rules.example" / "context.yml"


def fails(text, fragment, line=None):
    with pytest.raises(SideFileError) as exc:
        parse_context_config(text)
    assert fragment in exc.value.args[0]
    if line is not None:
        assert exc.value.line == line
    return exc.value


def test_example_parses():
    cfg = parse_context_config(EXAMPLE.read_text(encoding="utf-8"))
    assert cfg.networks["MiCasa_5G"].name == "casa"
    assert cfg.networks["Empresa-Corp"].location == "oficina"
    assert cfg.places == {"casa", "oficina"}
    assert list(cfg.modes) == ["casa", "trabajo", "no-molestar"]
    assert cfg.modes["no-molestar"].min_priority == "high"
    assert cfg.modes["no-molestar"].aliases == ("no molestar", "silencio")
    assert cfg.ttl == {"location": dt.timedelta(hours=12), "network": dt.timedelta(hours=12)}
    assert cfg.override_max == dt.timedelta(hours=12)


def test_empty_file_and_comment_only_are_empty_config():
    assert parse_context_config("") == EMPTY_CONTEXT_CONFIG
    assert parse_context_config("# nada\n") == EMPTY_CONTEXT_CONFIG
    assert EMPTY_CONTEXT_CONFIG.ttl["network"] == dt.timedelta(hours=12)
    assert UNKNOWN_NETWORK == "otra"


def test_defaults():
    cfg = parse_context_config("modes:\n  casa: {}\n  noche: null\n")
    assert cfg.modes["casa"].min_priority == "min" and cfg.modes["casa"].aliases == ()
    assert cfg.modes["noche"].min_priority == "min"
    assert cfg.override_max == dt.timedelta(hours=12)
    assert cfg.networks == {} and cfg.places == frozenset()


def test_invalid_yaml_and_non_mapping():
    fails("a: [x\n", "")
    fails("- a\n- b\n", "mapping")


def test_unknown_top_level_key():
    fails("ok: 1\n", "ok", 1)
    fails("places: []\nfoo: 1\n", "foo", 2)


def test_networks_rules():
    fails("networks: x\n", "networks", 1)
    fails("networks:\n  - ssid: a\n    name: Casa\n", "name", 3)
    fails("networks:\n  - ssid: a\n    name: otra\n", "otra", 3)
    fails("networks:\n  - ssid: ''\n    name: casa\n", "ssid", 2)
    fails("networks:\n  - ssid: a\n", "name", 2)
    fails("networks:\n  - ssid: a\n    name: x\n    extra: 1\n", "extra", 4)
    fails("networks:\n  - ssid: a\n    name: x\n    location: nope\n", "location", 4)
    fails("networks:\n  - {ssid: a, name: x}\n  - {ssid: a, name: y}\n", "duplicate", 3)
    fails(f"networks:\n  - ssid: {'ñ' * 17}\n    name: x\n", "32", 2)
    fails("networks:\n" + "".join(f"  - {{ssid: s{i}, name: n}}\n" for i in range(51)), "50")


def test_networks_valid_location():
    cfg = parse_context_config("places: [casa]\nnetworks:\n  - {ssid: a, name: x, location: casa}\n")
    assert cfg.networks["a"].location == "casa"
    assert parse_context_config("networks:\n  - {ssid: a, name: x}\n").networks["a"].location is None


def test_places_rules():
    fails("places: x\n", "places", 1)
    fails("places: [Casa]\n", "Casa", 1)
    fails("places: [a, a]\n", "duplicate", 1)
    fails("places:\n  - a\n  - A\n", "A", 3)
    fails("places:\n  - a\n  - a\n", "duplicate", 3)
    fails("places: [" + ",".join(f"p{i}" for i in range(51)) + "]\n", "50")
    fails("places: [1a]\n", "1a")


def test_modes_rules():
    fails("modes: []\n", "modes", 1)
    fails("modes:\n  Casa: {}\n", "Casa", 2)
    fails("modes:\n  casa: {min_priority: urgent}\n", "min_priority", 2)
    fails("modes:\n  casa: {min_priority: nope}\n", "min_priority", 2)
    fails("modes:\n  casa: {foo: 1}\n", "foo", 2)
    fails("modes:\n  casa: {aliases: x}\n", "aliases", 2)
    fails("modes:\n  casa: {aliases: ['']}\n", "aliases", 2)
    fails(f"modes:\n  casa: {{aliases: ['{'x' * 41}']}}\n", "40", 2)
    fails("modes:\n" + "".join(f"  m{i}: {{}}\n" for i in range(21)), "20")
    fails("modes:\n  casa: {}\n  otro: {aliases: [Casa]}\n", "duplicate", 3)
    fails("modes:\n  no-molestar: {}\n  b: {aliases: ['no molestar']}\n", "duplicate", 3)
    fails("modes:\n  a: {aliases: [x, X]}\n", "duplicate", 2)
    fails('modes:\n  a: {aliases: ["más tarde"]}\n  b: {aliases: ["mas  tarde"]}\n', "duplicate", 3)


@pytest.mark.parametrize("p", ["min", "low", "default", "high", "max"])
def test_modes_priorities(p):
    assert parse_context_config(f"modes:\n  a: {{min_priority: {p}}}\n").modes["a"].min_priority == p


def test_ttl_and_override():
    cfg = parse_context_config("ttl_hours: {location: 1}\noverride_max_hours: 72\n")
    assert cfg.ttl == {"location": dt.timedelta(hours=1), "network": dt.timedelta(hours=12)}
    assert cfg.override_max == dt.timedelta(hours=72)
    fails("ttl_hours: 5\n", "ttl_hours", 1)
    fails("ttl_hours: {other: 5}\n", "other", 1)
    fails("ttl_hours: {location: 0}\n", "location", 1)
    fails("ttl_hours: {network: 169}\n", "network", 1)
    fails("ttl_hours: {network: 1.5}\n", "network", 1)
    fails("ttl_hours: {network: true}\n", "network", 1)
    fails("override_max_hours: 73\n", "override_max_hours", 1)
    fails("override_max_hours: 0\n", "override_max_hours", 1)
    fails("override_max_hours: x\n", "override_max_hours", 1)
