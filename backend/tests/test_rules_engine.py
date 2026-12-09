from __future__ import annotations

import datetime as dt
import logging
from zoneinfo import ZoneInfo

import pytest

from app.rules import conditions
from app.rules.engine import evaluate
from tests.rules_helpers import UTC, ctx, event, madrid, make_rule


def order(plan):
    return [o.rule.id for o in plan.outcomes]


def test_priority_then_id_order():
    rules = [make_rule("a"), make_rule("c"), make_rule("b", priority=10)]
    assert order(evaluate(event(), rules, ctx())) == ["b", "a", "c"]


def test_disabled_and_non_matching_rules_produce_no_outcome():
    rules = [make_rule("off", enabled=False), make_rule("other", when="x.y"), make_rule("on")]
    assert order(evaluate(event(), rules, ctx())) == ["on"]


def test_matching_stop_rule_skips_lower_ones():
    rules = [make_rule("hi", priority=10, stop=True), make_rule("lo1"), make_rule("lo2")]
    plan = evaluate(event(), rules, ctx())
    assert [(o.status, o.skipped_by) for o in plan.outcomes] == [
        ("matched", None),
        ("skipped", "hi"),
        ("skipped", "hi"),
    ]


def test_non_matching_stop_rule_stops_nothing():
    rules = [
        make_rule("hi", priority=10, stop=True, if_="  subject: {contains_any: [zzz]}"),
        make_rule("lo"),
    ]
    plan = evaluate(event(subject="hola"), rules, ctx())
    assert [o.status for o in plan.outcomes] == ["no_match", "matched"]


def test_skipped_rules_do_not_evaluate_conditions():
    boom = make_rule("lo", if_="  subject: {matches: 'x'}")
    rules = [make_rule("hi", priority=5, stop=True), boom]
    assert [o.status for o in evaluate(event(subject="x"), rules, ctx()).outcomes] == ["matched", "skipped"]


def test_dry_run_stop_would_stop_but_does_not():
    rules = [make_rule("hi", priority=10, stop=True, dry_run=True), make_rule("lo")]
    plan = evaluate(event(), rules, ctx())
    assert plan.outcomes[0].would_stop is True
    assert [o.status for o in plan.outcomes] == ["matched", "matched"]


def test_matcher_exception_is_no_match(caplog):
    bad = make_rule("bad")
    object.__setattr__(bad.when, "matches", lambda ev: 1 / 0)
    with caplog.at_level(logging.ERROR):
        plan = evaluate(event(), [bad, make_rule("ok")], ctx())
    assert order(plan) == ["ok"]
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_regex_timeout_becomes_error_outcome(monkeypatch, caplog):
    monkeypatch.setattr(conditions, "MATCH_TIMEOUT_S", 0.01)
    r = make_rule("slow", if_="  subject: {matches: '^(a|aa)+$'}")
    with caplog.at_level(logging.WARNING):
        plan = evaluate(event(subject="a" * 60 + "b"), [r, make_rule("next")], ctx())
    by_id = {o.rule.id: o for o in plan.outcomes}
    out = by_id["slow"]
    assert out.status == "no_match"
    assert out.error == "condition error: regex timeout (10 ms) on subject"
    assert "regex timeout rule=slow field=subject" in caplog.text
    assert by_id["next"].status == "matched"


def test_generic_condition_exception_has_error(caplog):
    r = make_rule("bug")
    object.__setattr__(r, "condition", lambda ev, c: 1 / 0)
    with caplog.at_level(logging.ERROR):
        out = evaluate(event(), [r], ctx()).outcomes[0]
    assert out.status == "no_match"
    assert out.error == "condition error: division by zero"


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        # DST start 2026-03-29 (02:00 -> 03:00), DST end 2026-10-25 (03:00 -> 02:00)
        (dt.datetime(2026, 3, 28, 22, 30, tzinfo=UTC), True),  # 23:30 CET
        (dt.datetime(2026, 3, 29, 4, 59, tzinfo=UTC), True),  # 06:59 CEST
        (dt.datetime(2026, 3, 29, 5, 0, tzinfo=UTC), False),  # 07:00 CEST
        (dt.datetime(2026, 3, 29, 21, 30, tzinfo=UTC), True),  # 23:30 CEST
        (dt.datetime(2026, 10, 24, 21, 30, tzinfo=UTC), True),  # 23:30 CEST
        (dt.datetime(2026, 10, 25, 5, 59, tzinfo=UTC), True),  # 06:59 CET
        (dt.datetime(2026, 10, 25, 6, 0, tzinfo=UTC), False),  # 07:00 CET
        (dt.datetime(2026, 12, 9, 12, 0, tzinfo=UTC), False),
    ],
)
def test_time_between_wraps_midnight_across_dst(utc, expected):
    r = make_rule("night", if_='  time: {between: ["22:00", "07:00"]}')
    now = utc.astimezone(ZoneInfo("Europe/Madrid"))
    assert (evaluate(event(), [r], ctx(now)).outcomes[0].status == "matched") is expected


def test_time_uses_now_not_event_ts():
    r = make_rule("night", if_='  time: {between: ["22:00", "07:00"]}')
    assert evaluate(event(), [r], ctx(madrid(2026, 12, 9, 23, 30))).outcomes[0].status == "matched"
