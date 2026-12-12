from __future__ import annotations

import asyncio

import pytest

from app.bus import Event
from app.rules.engine import evaluate
from app.rules.model import parse_rule
from app.rules.registry import Registry, default_registry
from tests.rules_helpers import ctx, event


def test_fake_plugins_load_and_run_without_engine_changes():
    reg = default_registry()
    reg.register_trigger(
        "test.ping",
        validate=lambda p: {"n": int(p["n"])},
        match=lambda ev, params, rid: ev.type == "test.ping" and ev.data.get("n") == params["n"],
    )
    reg.register_condition("equals", lambda arg: lambda value, c: value == arg)
    reg.register_condition_key("flag", lambda arg: lambda c: c.extras.get("flag") == arg)
    recorded = []

    async def record(params, actx):
        recorded.append(params)
        return {}

    reg.register_action("test.record", lambda p: None, record)

    text = """
id: ping-rule
when:
  test.ping: {n: 3}
if:
  all:
    - flag: on
    - word: {equals: hola}
then:
  - test.record: {msg: "{{ word }}"}
"""
    r = parse_rule(text, "ping-rule.yml", reg)
    assert r.when.params == {"n": 3}
    good = event("test.ping", n=3, word="hola")
    other_n = event("test.ping", n=4, word="hola")
    flagged = ctx(extras={"flag": "on"})

    plan = evaluate(good, [r], flagged)
    assert [o.status for o in plan.outcomes] == ["matched"]
    assert evaluate(other_n, [r], flagged).outcomes == ()
    assert evaluate(good, [r], ctx(extras={"flag": None})).outcomes[0].status == "no_match"
    assert asyncio.run(record({"a": 1}, None)) == {}  # the action is callable via the registry spec
    assert reg.get_action("test.record").execute is record


def test_duplicate_names_raise():
    reg = default_registry()
    with pytest.raises(ValueError):
        reg.register_trigger("schedule")
    with pytest.raises(ValueError):
        reg.register_condition("matches", lambda a: lambda v, c: True)
    with pytest.raises(ValueError):
        reg.register_condition_key("time", lambda a: lambda c: True)
    reg.register_context("mode", None)
    with pytest.raises(ValueError):
        reg.register_context("mode", None)
    reg.register_action("a.b", lambda p: None, None)
    with pytest.raises(ValueError):
        reg.register_action("a.b", lambda p: None, None)


def test_actions_accessor_is_a_copy_and_replace_action_changes_one_field():
    reg = Registry()
    reg.register_action("a.b", lambda p: None, None, 5)
    assert reg.actions["a.b"].timeout_s == 5
    reg.actions.pop("a.b")  # a copy: the registry is untouched
    assert "a.b" in reg.actions
    reg.replace_action("a.b", timeout_s=0.3)
    assert reg.get_action("a.b").timeout_s == 0.3 and reg.get_action("a.b").name == "a.b"
    with pytest.raises(ValueError):
        reg.replace_action("nope", timeout_s=1)


@pytest.mark.parametrize("key", ["all", "any", "not", "a.b"])
def test_reserved_condition_keys_raise(key):
    with pytest.raises(ValueError):
        Registry().register_condition_key(key, lambda a: lambda c: True)


async def _noop(ctx):
    return None


@pytest.mark.parametrize("job_id", ["rule:x", "rule:abc", "Bad:x", "nocolon", "a:B"])
def test_bad_job_ids_raise(job_id):
    with pytest.raises(ValueError):
        Registry().register_job(job_id, _noop, every_s=60)


def test_job_needs_exactly_one_schedule():
    reg = Registry()
    with pytest.raises(ValueError):
        reg.register_job("x:a", _noop)
    with pytest.raises(ValueError):
        reg.register_job("x:a", _noop, cron="0 3 * * *", every_s=60)
    with pytest.raises(ValueError):
        reg.register_job("x:a", _noop, every_s=59)
    with pytest.raises(ValueError):
        reg.register_job("x:a", _noop, cron="0 3 * * 1")  # numeric day of week
    with pytest.raises(ValueError):
        reg.register_job("x:a", _noop, cron="0 3 * *")


def test_valid_jobs_and_duplicate_job():
    reg = Registry()
    reg.register_job("x:every", _noop, every_s=60)
    reg.register_job("builtin:backup", _noop, cron="30 3 * * *", catch_up=False)
    assert reg.jobs["x:every"].every_s == 60
    assert reg.jobs["builtin:backup"].catch_up is False
    with pytest.raises(ValueError):
        reg.register_job("x:every", _noop, every_s=120)


def test_default_registry_has_builtins():
    reg = default_registry()
    assert reg.get_trigger("schedule") is not None
    for op in ("in_list", "matches", "contains_any"):
        assert reg.get_operator(op) is not None
    for key in ("time", "day"):
        assert reg.get_condition_key(key) is not None


def test_schedule_matcher_checks_rule_id():
    reg = default_registry()
    reg.register_action("test.record", lambda p: None, None)
    r = parse_rule(
        "id: morning\nwhen:\n  schedule: {cron: '30 7 * * mon-fri'}\nthen:\n  - test.record: {}\n",
        "morning.yml",
        reg,
    )
    assert r.when.params == {"cron": "30 7 * * mon-fri", "timezone": "Europe/Madrid"}
    assert r.when.matches(Event("schedule", event().ts, None, {"rule_id": "morning"}))
    assert not r.when.matches(Event("schedule", event().ts, None, {"rule_id": "other"}))
    assert not r.when.matches(event("email.received", rule_id="morning"))


def test_job_cron_with_dom_and_dow_is_rejected():
    reg = Registry()
    with pytest.raises(ValueError, match="restricted day-of-month combined with a restricted day-of-week"):
        reg.register_job("x:a", _noop, cron="0 3 1 * mon")
