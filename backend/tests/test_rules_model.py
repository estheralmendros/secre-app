from __future__ import annotations

import hashlib

import pytest

from app.rules.model import RuleError, parse_rule
from tests.rules_helpers import REG, event, registry_with_actions

REGISTRY = registry_with_actions()

BASE = """id: r1
when: email.received
then:
  - test.record: {a: 1}
"""


def parse(text, name="r1.yml", reg=REGISTRY):
    return parse_rule(text, name, reg)


def err(text, name="r1.yml"):
    with pytest.raises(RuleError) as exc:
        parse(text, name)
    return exc.value


def test_minimal_rule_defaults():
    r = parse(BASE)
    assert (r.id, r.description, r.enabled, r.dry_run, r.priority, r.stop) == (
        "r1",
        "",
        True,
        False,
        0,
        False,
    )
    assert r.condition is None
    assert r.when.name == "email.received" and r.when.params == {}
    assert [(a.name, a.params) for a in r.then] == [("test.record", {"a": 1})]
    assert r.source_file == "r1.yml"
    assert r.source_hash == hashlib.sha256(BASE.encode()).hexdigest()


def test_full_rule():
    text = """id: vip
description: VIP con urgencia
enabled: false
dry_run: true
priority: -5
stop: true
when: email.received
if:
  all:
    - from: {in_list: vip}
    - subject: {matches: "(?i)urgente"}
then:
  - test.record: {title: "VIP: {{ from }}"}
"""
    r = parse(text, "vip.yml")
    assert (r.description, r.enabled, r.dry_run, r.priority, r.stop) == (
        "VIP con urgencia",
        False,
        True,
        -5,
        True,
    )
    assert r.condition is not None
    assert r.then[0].compiled is not None


def test_string_trigger_matches_exact_type_and_unregistered_types_are_valid():
    r = parse(BASE.replace("email.received", "context.wifi_connected"))
    assert r.when.matches(event("context.wifi_connected"))
    assert not r.when.matches(event("email.received"))


def test_schedule_mapping_trigger_normalises_params():
    text = (
        "id: r1\nwhen:\n  schedule: {cron: '30 7 * * mon-fri', timezone: UTC}\nthen:\n  - test.record: {}\n"
    )
    assert parse(text).when.params == {"cron": "30 7 * * mon-fri", "timezone": "UTC"}


@pytest.mark.parametrize(
    ("edit", "message", "line"),
    [
        (lambda t: t.replace("id: r1\n", ""), "missing required key 'id'", 1),
        (lambda t: t.replace("when: email.received\n", ""), "missing required key 'when'", 1),
        (lambda t: t.replace("then:\n  - test.record: {a: 1}\n", ""), "missing required key 'then'", 1),
        (lambda t: t + "extra: 1\n", "unknown key 'extra'", 5),
        (lambda t: t.replace("id: r1", "id: R_1"), "'id' must match", 1),
        (lambda t: t.replace("id: r1", "id: other"), "does not match file name", 1),
        (lambda t: t + "enabled: yes please\n", "'enabled' must be a boolean", 5),
        (lambda t: t + "priority: 1001\n", "'priority' must be between", 5),
        (lambda t: t + "priority: true\n", "'priority' must be an integer", 5),
        (lambda t: t + "description: " + "x" * 501 + "\n", "'description' must be at most 500", 5),
        (lambda t: t + "stop: 1\n", "'stop' must be a boolean", 5),
        (lambda t: t.replace("when: email.received", "when: Bad"), "'when' is not a valid event type", 2),
        (lambda t: t.replace("when: email.received", "when: schedule"), "needs parameters", 2),
        (lambda t: t.replace("when: email.received", "when: [a]"), "'when' must be", 2),
        (lambda t: t.replace("when: email.received", "when: {nope: {}}"), "unknown trigger 'nope'", 2),
        (lambda t: t.replace("when: email.received", "when: {a.b: 1, c.d: 2}"), "exactly one trigger", 2),
        (
            lambda t: t.replace("  - test.record: {a: 1}", "  - nothing.here: {}"),
            "unknown action 'nothing.here'",
            4,
        ),
        (lambda t: t.replace("  - test.record: {a: 1}", "  - {test.record: 1, b: 2}"), "single key", 4),
        (lambda t: t.replace("  - test.record: {a: 1}", "  - hola"), "single key", 4),
        (
            lambda t: t.replace("  - test.record: {a: 1}", "  - test.record: '{{ oops'"),
            "template syntax error",
            4,
        ),
        (lambda t: t.replace("then:\n  - test.record: {a: 1}", "then: []"), "non-empty list", 3),
    ],
)
def test_grammar_errors_have_message_and_line(edit, message, line):
    e = err(edit(BASE))
    assert message in e.message
    assert e.line == line


def test_schedule_errors():
    base = "id: r1\nwhen:\n  schedule: {SCHED}\nthen:\n  - test.record: {}\n"

    def e(s):
        with pytest.raises(RuleError) as exc:
            parse(base.replace("SCHED", s))
        return exc.value

    assert "needs 'cron'" in e("timezone: UTC").message
    assert "unknown schedule key" in e("cron: '0 7 * * *', foo: 1").message
    assert "invalid timezone" in e("cron: '0 7 * * *', timezone: Mars/Base").message
    assert "5 fields" in e("cron: '0 7 * *'").message
    assert "numbers are not accepted" in e("cron: '0 7 * * 1'").message
    assert "numbers are not accepted" in e("cron: '0 7 * * 1-5'").message
    assert "invalid cron" in e("cron: '99 7 * * *'").message
    assert e("cron: '0 7 * * 1'").line == 3
    parse(base.replace("SCHED", "cron: '0 7 * * mon,wed-fri'"))
    parse(base.replace("SCHED", "cron: '0 7 * * *'"))


def test_invalid_yaml_and_wrong_shape():
    e = err("id: r1\nwhen: [unclosed\n")
    assert "invalid YAML" in e.message and e.line is not None
    assert "mapping" in err("- a\n- b\n").message
    assert "invalid YAML" in err("id: r1\nid: r1\n").message  # duplicate key


def test_condition_errors_carry_line():
    text = BASE.replace("then:", "if:\n  subject: {equal: x}\nthen:")
    e = err(text)
    assert "unknown operator 'equal'" in e.message and e.line == 4
    assert e.path.startswith("if")


def test_unknown_operator_in_default_registry_without_actions():
    with pytest.raises(RuleError, match="unknown action"):
        parse_rule(BASE, "r1.yml", REG)


def test_string_when_rejects_event_types_longer_than_the_bus_allows():
    long_type = "a." + "b" * 64
    with pytest.raises(RuleError, match="not a valid event type"):
        parse(BASE.replace("email.received", long_type))


def test_plugin_validator_value_errors_become_rule_errors():
    reg = registry_with_actions()

    def bad(_params):
        raise ValueError("boom")

    reg.register_action("test.bad", bad, lambda p, c: None)
    reg.register_trigger("test.trig", bad)
    with pytest.raises(RuleError, match="boom") as exc:
        parse(BASE.replace("test.record: {a: 1}", "test.bad: {a: 1}"), reg=reg)
    assert exc.value.path == "then.0.test.bad"
    with pytest.raises(RuleError, match="boom") as exc:
        parse(BASE.replace("when: email.received", "when:\n  test.trig: {a: 1}"), reg=reg)
    assert exc.value.path == "when.test.trig"


def test_template_syntax_error_carries_the_full_path():
    text = BASE.replace("test.record: {a: 1}", 'notify: {title: "{{ oops"}')
    assert err(text).path == "then.0.notify.title"


@pytest.mark.parametrize(
    "cron, message",
    [
        ("0 8 1 * mon", "restricted day-of-month combined with a restricted day-of-week"),
        ("0 8 1,15 * mon-fri", "restricted day-of-month combined with a restricted day-of-week"),
        ("0 8 * * */2", "step on '*' in day_of_week"),
    ],
)
def test_cron_semantics_that_differ_from_crontab_are_rejected(cron, message):
    text = f"id: r1\nwhen:\n  schedule: {{cron: '{cron}'}}\nthen:\n  - test.record: {{}}\n"
    assert message in err(text).message


def test_cron_unrestricted_or_single_restriction_still_loads():
    for cron in ("0 8 1 * *", "0 8 * * mon-fri", "0 8 */2 * *", "0 8 * * mon/2", "0 8 1 * *"):
        parse(f"id: r1\nwhen:\n  schedule: {{cron: '{cron}'}}\nthen:\n  - test.record: {{}}\n")


def test_parse_then_is_public_and_returns_action_calls():
    from app.rules.model import parse_then
    from app.rules.registry import default_registry

    calls = parse_then({"then": [{"notify": {"title": "t"}}]}, default_registry())
    assert [c.name for c in calls] == ["notify"]
