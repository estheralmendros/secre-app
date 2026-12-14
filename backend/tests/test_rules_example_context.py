"""The shipped context rules (specs/phone-signals/prd4.md section 6)."""

from __future__ import annotations

import pytest

from app.rules.model import parse_rule
from app.rules.registry import default_registry
from tests.rules_helpers import EXAMPLES_DIR, ctx, madrid

NAMES = (
    "contexto-wifi-casa",
    "contexto-noche",
    "contexto-manana",
    "contexto-alarma",
    "contexto-oficina",
)


def load(name):
    path = EXAMPLES_DIR / f"{name}.yml"
    text = path.read_text(encoding="utf-8")
    return text, parse_rule(text, path.name, default_registry())


def test_every_contexto_file_is_covered():
    assert sorted(p.stem for p in EXAMPLES_DIR.glob("contexto-*.yml")) == sorted(NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_parses_enabled_and_dry_run_exactly_once(name):
    text, rule = load(name)
    assert rule.id == name
    assert text.count("dry_run: true") == 1
    assert rule.dry_run is True and rule.enabled is True and rule.priority == 0


def wifi(hour, minute, network="casa"):
    _, rule = load("contexto-wifi-casa")
    c = ctx(now=madrid(2026, 12, 14, hour, minute), extras={"context": {"network": network}})
    return rule.condition(None, c)


def test_wifi_casa_window_is_start_inclusive_end_exclusive():
    assert wifi(21, 59) is True
    assert wifi(7, 0) is True
    assert wifi(22, 0) is False
    assert wifi(6, 59) is False


def test_wifi_casa_needs_the_home_network():
    assert wifi(12, 0, network="oficina") is False
    assert wifi(12, 0, network=None) is False


def test_wifi_casa_triggers_on_wifi_and_sets_casa():
    _, rule = load("contexto-wifi-casa")
    assert rule.when.name == "context.wifi_connected"
    assert [(a.name, a.params) for a in rule.then] == [("context.set_mode", {"mode": "casa"})]


def test_schedules_and_modes():
    _, noche = load("contexto-noche")
    _, manana = load("contexto-manana")
    assert noche.condition is None and manana.condition is None
    assert [(a.name, a.params) for a in noche.then] == [("context.set_mode", {"mode": "no-molestar"})]
    assert [(a.name, a.params) for a in manana.then] == [("context.set_mode", {"mode": "casa"})]
    assert "0 22 * * *" in (EXAMPLES_DIR / "contexto-noche.yml").read_text(encoding="utf-8")
    assert "0 7 * * *" in (EXAMPLES_DIR / "contexto-manana.yml").read_text(encoding="utf-8")


def test_alarma_ends_the_night_before_the_summary_and_bypasses_the_mode():
    text, rule = load("contexto-alarma")
    assert rule.when.name == "context.alarm_dismissed"
    assert [a.name for a in rule.then] == ["context.set_mode", "calendar.summary"]
    assert rule.then[0].params == {"mode": "casa"}
    assert rule.then[1].params == {"bypass_mode": True}
    assert "calendario-resumen-manana" in text


def test_oficina_needs_the_office_location():
    _, rule = load("contexto-oficina")
    assert rule.when.name == "context.geofence_enter"
    assert [a.name for a in rule.then] == ["calendar.next"]
    assert rule.condition(None, ctx(extras={"context": {"location": "oficina"}})) is True
    assert rule.condition(None, ctx(extras={"context": {"location": "casa"}})) is False
    assert rule.condition(None, ctx(extras={"context": {"location": None}})) is False
