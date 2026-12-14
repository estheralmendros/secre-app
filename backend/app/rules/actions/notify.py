"""``notify`` action: ntfy publish + WebSocket broadcast through the Notifier."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.rules.actions import ActionError
from app.rules.model import RuleError
from app.rules.registry import ActionContext, Registry

_KEYS = {"title", "body", "priority", "tags", "topic", "bypass_mode"}
_PRIORITIES = ("min", "low", "default", "high", "max")


def _is_template(s: str) -> bool:
    return "{{" in s or "{%" in s


def validate(params: Any) -> None:
    if not isinstance(params, Mapping):
        raise RuleError("notify needs a mapping with at least 'title'")
    unknown = sorted(set(params) - _KEYS)
    if unknown:
        raise RuleError(f"unknown notify key '{unknown[0]}'")
    title = params.get("title")
    if not isinstance(title, str) or not title:
        raise RuleError("notify needs a non-empty string 'title'")
    for key in ("body", "topic"):
        if key in params and not isinstance(params[key], str):
            raise RuleError(f"notify '{key}' must be a string")
    prio = params.get("priority", "default")
    if not isinstance(prio, str) or (prio not in _PRIORITIES and not _is_template(prio)):
        raise RuleError(f"notify 'priority' must be one of {', '.join(_PRIORITIES)}")
    if "bypass_mode" in params and not isinstance(params["bypass_mode"], bool):
        raise RuleError("notify 'bypass_mode' must be true or false")
    tags = params.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise RuleError("notify 'tags' must be a list of strings")


async def execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    priority = params.get("priority", "default")
    if priority not in _PRIORITIES:
        raise ActionError(f"invalid priority {priority!r}")
    ntfy_id = await ctx.notifier.notify(
        params["title"],
        params.get("body", ""),
        priority,
        params.get("tags", ()),
        params.get("topic") or None,
        rule=ctx.rule.id,
        bypass_mode=params.get("bypass_mode") is True,
    )
    return {"ntfy_id": ntfy_id or None}


def register(registry: Registry) -> None:
    registry.register_action("notify", validate, execute)
