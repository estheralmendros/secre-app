"""The shipped search rule (specs/local-search/prd4.md section 4)."""

from __future__ import annotations

from app.rules.model import parse_rule
from app.rules.registry import default_registry
from app.rules.templates import build_context, render_params
from tests.rules_helpers import EXAMPLES_DIR, event, madrid

PATH = EXAMPLES_DIR / "search-voice.yml"


def load():
    return parse_rule(PATH.read_text(encoding="utf-8"), PATH.name, default_registry())


def test_loads_as_a_dry_run_priority_zero_rule():
    rule = load()
    assert PATH.read_text(encoding="utf-8").count("dry_run: true") == 1
    assert (rule.id, rule.enabled, rule.dry_run, rule.priority) == ("search-voice", True, True, 0)
    assert rule.when.name == "voice.search"
    assert [a.name for a in rule.then] == ["search.run"]


def test_renders_the_spoken_text_as_the_query():
    rule = load()
    ctx = build_context(event("voice.search", q="presupuesto caldera"), rule, madrid(2026, 12, 13, 10, 0))
    assert render_params(rule.then[0].compiled, ctx) == {"q": "presupuesto caldera", "limit": 5}
