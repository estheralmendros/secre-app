"""The shipped calendar rules (specs/calendar/prd3.md section 7)."""

from __future__ import annotations

import datetime as dt

import pytest

from app.agenda.related import EmailCandidate
from app.agenda.starting import event_data
from app.rules.loader import RESERVED_FILES
from app.rules.model import parse_rule
from app.rules.registry import default_registry
from app.rules.templates import build_context, render_params
from tests.rules_helpers import EXAMPLE_IDS, EXAMPLES_DIR, event, madrid
from tests.test_agenda_starting import up

NAMES = ("calendario-resumen-manana", "calendario-reunion")


def test_all_example_rules_load():
    files = sorted(f for f in EXAMPLES_DIR.glob("*.yml") if f.name not in RESERVED_FILES)
    assert len(files) == len(EXAMPLE_IDS)
    for f in files:
        parse_rule(f.read_text(encoding="utf-8"), f.name, default_registry())


@pytest.mark.parametrize("name", NAMES)
def test_dry_run_true_exactly_once_and_priority_zero(name):
    rule = parse_rule(
        (EXAMPLES_DIR / f"{name}.yml").read_text(encoding="utf-8"), f"{name}.yml", default_registry()
    )
    assert (EXAMPLES_DIR / f"{name}.yml").read_text(encoding="utf-8").count("dry_run: true") == 1
    assert rule.dry_run is True and rule.enabled is True and rule.priority == 0


def render(related, **over):
    name = "calendario-reunion"
    rule = parse_rule(
        (EXAMPLES_DIR / f"{name}.yml").read_text(encoding="utf-8"), f"{name}.yml", default_registry()
    )
    ev = up(start=dt.datetime(2026, 12, 14, 10, tzinfo=dt.UTC), **over)
    data = event_data(ev, 10, related)
    e = event("calendar.event_starting", **data)
    ctx = build_context(e, rule, madrid(2026, 12, 14, 10, 50))
    return render_params(rule.then[0].compiled, ctx)


def test_reunion_renders_the_mockup():
    related = [
        EmailCandidate(
            812, "Ana García", "ana@example.com", "Re: Revisión trimestral: cifras", "2026-12-13T17:02:11Z"
        ),
        EmailCandidate(813, "", "luis@example.com", "Presupuesto trimestral", "2026-12-13T18:00:00Z"),
    ]
    out = render(related)
    assert out["title"] == "Reunión en 10 min: Revisión trimestral"
    assert out["body"] == (
        "11:00-12:00 · Sala 2\n✉ Ana García — Re: Revisión trimestral: cifras"
        "\n✉ luis@example.com — Presupuesto trimestral"
    )
    assert out["priority"] == "high" and out["tags"] == ["calendar"]


def test_reunion_without_location_or_related_is_just_the_times():
    out = render([], location="", title="")
    assert out["body"] == "11:00-12:00"
    assert out["title"] == "Reunión en 10 min: (sin título)"
