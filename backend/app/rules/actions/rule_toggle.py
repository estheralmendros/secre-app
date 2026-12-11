"""``rule.enable`` / ``rule.disable``: ``rule.disable: other-rule``. File I/O runs off the loop."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from app.rules.actions import ActionError
from app.rules.model import RULE_ID_RE, RuleError
from app.rules.registry import ActionContext, Registry


def validate(params: Any) -> None:
    if not isinstance(params, str) or not params:
        raise RuleError("expected a rule id, e.g. 'rule.disable: other-rule'")
    if "{{" not in params and "{%" not in params and RULE_ID_RE.fullmatch(params) is None:
        raise RuleError(f"invalid rule id {params!r}: must match {RULE_ID_RE.pattern}")


def _make(enabled: bool):
    async def execute(params: Any, ctx: ActionContext) -> Mapping[str, Any]:
        rule_id = params
        if not isinstance(rule_id, str) or RULE_ID_RE.fullmatch(rule_id) is None:
            raise ActionError(f"invalid rule id {rule_id!r}")
        try:
            await asyncio.to_thread(ctx.rule_writer.set_enabled, rule_id, enabled)
        except LookupError:
            raise ActionError(f"unknown or invalid rule: {rule_id}") from None
        except RuleError as exc:
            raise ActionError(f"cannot update rule {rule_id}: {exc.message}") from None
        return {"rule": rule_id, "enabled": enabled}

    return execute


def register(registry: Registry) -> None:
    registry.register_action("rule.enable", validate, _make(True))
    registry.register_action("rule.disable", validate, _make(False))
