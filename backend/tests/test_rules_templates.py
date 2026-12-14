from __future__ import annotations

import pytest

from app.rules.model import RuleError
from app.rules.templates import (
    MAX_RENDERED_CHARS,
    TemplateError,
    build_context,
    compile_params,
    render_params,
)
from tests.rules_helpers import event, madrid, make_rule


def render(params, ev=None, now=None):
    r = make_rule()
    c = build_context(ev or event(subject="Hola", **{"from": "a@b.c"}), r, now or madrid(2026, 12, 9, 8, 5))
    return render_params(compile_params(params), c)


def test_data_keys_event_now_rule_in_context():
    out = render(
        {
            "title": "{{ subject }} de {{ from }}",
            "body": [
                "{{ event.type }}|{{ event.ts }}|{{ event.data.subject }}",
                "{{ now.strftime('%H:%M') }}",
            ],
            "x": {"r": "{{ rule.id }}"},
            "n": 5,
        }
    )
    assert out == {
        "title": "Hola de a@b.c",
        "body": ["email.received|2026-12-09T07:00:00Z|Hola", "08:05"],
        "x": {"r": "r"},
        "n": 5,
    }


def test_undefined_variable_fails_with_message():
    with pytest.raises(TemplateError, match=r"^template error: 'nope' is undefined$"):
        render("{{ nope }}")


def test_default_filter_makes_optional_fields_ok():
    assert render("[{{ nope | default('') }}]") == "[]"


def test_sandbox_blocks_dunder_access():
    with pytest.raises(TemplateError, match="template error"):
        render("{{ ''.__class__ }}")


def test_syntax_error_rejected_at_compile_time():
    with pytest.raises(RuleError, match="template syntax error"):
        compile_params({"a": ["{{ oops"]})


def test_rendered_output_is_capped_across_pieces():
    out = render("{{ 'x' * 3000 }}{{ 'y' * 3000 }}")
    assert len(out) == MAX_RENDERED_CHARS


@pytest.mark.parametrize(
    "expr",
    [
        "{{ 'x' * 10000 }}",
        "{{ 'x' * 1000000000 }}",
        "{{ 10000 * 'x' }}",
        "{{ [1, 2] * 1000000000 }}",
        "{{ (1, 2) * 1000000000 }}",
        "{{ 10 ** 100000 }}",
        "{{ 2 ** 5000 }}",
        "{% set s = 'x' * 4000 %}{{ s * 4000 }}",
    ],
)
def test_oversized_multiplication_and_exponent_are_template_errors(expr):
    with pytest.raises(TemplateError, match="template error"):
        render(expr)


def test_small_multiplication_and_exponent_still_work():
    assert (
        render("{{ 'ab' * 3 }}|{{ 2 * 3 }}|{{ 2 ** 10 }}|{{ 1.5 * 2 }}|{{ [1] * 2 }}")
        == "ababab|6|1024|3.0|[1, 1]"
    )


def test_extras_are_top_level_variables():
    r = make_rule()
    c = build_context(event(), r, madrid(2026, 12, 9, 8, 5), {"context": {"mode": "casa"}})
    assert render_params(compile_params("{{ context.mode }}"), c) == "casa"


def test_extras_shadow_event_data_and_default_is_none():
    r = make_rule()
    ev = event(context="from-event")
    now = madrid(2026, 12, 9, 8, 5)
    assert build_context(ev, r, now)["context"] == "from-event"
    assert build_context(ev, r, now, {"context": {"mode": "x"}})["context"] == {"mode": "x"}
    assert build_context(ev, r, now, None)["context"] == "from-event"
