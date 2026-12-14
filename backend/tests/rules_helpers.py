"""Shared builders for the rules tests."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from app.bus import Event
from app.rules.loader import RESERVED_FILES
from app.rules.model import Rule, parse_rule
from app.rules.registry import EvalContext, default_registry
from app.timeutil import MADRID

UTC = dt.UTC
REG = default_registry()
EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "rules.example"
EXAMPLE_IDS = sorted(
    p.stem for p in EXAMPLES_DIR.glob("*.yml") if p.name not in RESERVED_FILES
)  # the shipped rules, seeded into an empty dir


def event(type_: str = "email.received", **data) -> Event:
    return Event(type=type_, ts=dt.datetime(2026, 12, 9, 7, 0, tzinfo=UTC), device_id=None, data=data)


def madrid(y, mo, d, h, mi) -> dt.datetime:
    return dt.datetime(y, mo, d, h, mi, tzinfo=MADRID)


def ctx(now: dt.datetime | None = None, lists=None, extras=None) -> EvalContext:
    return EvalContext(
        lists={k: frozenset(v) for k, v in (lists or {}).items()},
        now=now or madrid(2026, 12, 9, 8, 0),
        extras=extras or {},
    )


def rule(
    rid: str = "r1", registry=None, when="email.received", then='- notify: {title: "t"}', extra="", if_=None
):
    """Parse a rule; ``then`` must use an action registered in ``registry``."""
    reg = registry or REG
    text = f"id: {rid}\nwhen: {when}\n{extra}"
    if if_:
        text += f"if:\n{if_}\n"
    text += f"then:\n  {then}\n"
    return parse_rule(text, f"{rid}.yml", reg)


def registry_with_actions():
    """default_registry plus a no-op action ``test.record``."""
    reg = default_registry()

    async def execute(params, actx):
        return {}

    reg.register_action("test.record", lambda p: None, execute)
    return reg


def make_rule(
    rid="r", priority=0, stop=False, dry_run=False, enabled=True, if_=None, when="email.received"
) -> Rule:
    flags = {"priority": priority, "stop": stop, "dry_run": dry_run, "enabled": enabled}
    extra = "".join(f"{k}: {str(v).lower()}\n" for k, v in flags.items())
    return rule(rid, registry_with_actions(), when=when, then="- test.record: {x: 1}", extra=extra, if_=if_)
