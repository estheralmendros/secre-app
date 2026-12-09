"""Pure rule evaluation: ``evaluate(event, rules, ctx) -> Plan`` (prd2 section 3)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.bus import Event
from app.rules.conditions import ConditionError
from app.rules.model import Rule
from app.rules.registry import EvalContext

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RuleOutcome:
    rule: Rule
    status: Literal["matched", "no_match", "skipped"]
    skipped_by: str | None = None
    would_stop: bool = False  # dry-run rule with stop: true that matched
    error: str | None = None  # "condition error: ..." (status is then no_match)


@dataclass(frozen=True)
class Plan:
    event: Event
    outcomes: tuple[RuleOutcome, ...]  # evaluation order


def _candidates(event: Event, rules: Sequence[Rule]) -> list[Rule]:
    found = []
    for rule in rules:
        if not rule.enabled:
            continue
        try:
            if rule.when.matches(event):
                found.append(rule)
        except Exception:
            log.exception("trigger matcher failed rule=%s", rule.id)
    return sorted(found, key=lambda r: (-r.priority, r.id))


def evaluate(event: Event, rules: Sequence[Rule], ctx: EvalContext) -> Plan:
    outcomes: list[RuleOutcome] = []
    stopped_by: str | None = None
    for rule in _candidates(event, rules):
        if stopped_by is not None:
            outcomes.append(RuleOutcome(rule, "skipped", skipped_by=stopped_by))
            continue
        error = None
        try:
            matched = rule.condition is None or bool(rule.condition(event, ctx))
        except Exception as exc:
            matched = False
            error = f"condition error: {exc}"
            if isinstance(exc, ConditionError) and exc.timeout:
                log.warning("regex timeout rule=%s field=%s", rule.id, exc.path)
            else:
                log.error("condition error rule=%s: %s", rule.id, exc)
        if not matched:
            outcomes.append(RuleOutcome(rule, "no_match", error=error))
            continue
        would_stop = rule.stop and rule.dry_run
        outcomes.append(RuleOutcome(rule, "matched", would_stop=would_stop))
        if rule.stop and not rule.dry_run:
            stopped_by = rule.id
    return Plan(event, tuple(outcomes))
