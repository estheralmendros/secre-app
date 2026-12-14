"""Rules plugin for the phone context: condition key ``context`` and the ``context`` provider
(specs/phone-signals/prd2.md sections 1.1 and 1.2). Actions arrive with prd4."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.context.config import NAME_RE
from app.rules.registry import EvalContext

if TYPE_CHECKING:
    from app.context.service import ContextService
    from app.rules.registry import Registry

log = logging.getLogger(__name__)

CONTEXT_KEYS = ("mode", "location", "network")
UNKNOWN_VARS: dict[str, str | None] = {"mode": None, "location": None, "network": None}
_NAME = re.compile(NAME_RE)


def context_vars(service: ContextService, now: datetime) -> dict[str, str | None]:
    """The snapshot as template/condition variables; total: any failure gives ``UNKNOWN_VARS``."""
    try:
        return service.snapshot(now).as_vars()
    except Exception as exc:
        log.warning("context provider failed: %s", f"{type(exc).__name__}: {exc}".rstrip(": "))
        return dict(UNKNOWN_VARS)


def register_provider(registry: Registry, service: ContextService) -> None:
    """Called by ``create_app`` once the service exists; skipped when the registry already has it."""
    if "context" in registry.contexts:
        return

    async def provider(now: datetime) -> dict[str, str | None]:
        return context_vars(service, now)

    registry.register_context("context", provider)


def _check_value(key: str, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        raise ValueError(f"context.{key}: {value!r} must be null or a name matching {NAME_RE}")
    return value


def compile_context(arg: Any) -> Callable[[EvalContext], bool]:
    if not isinstance(arg, Mapping) or not arg:
        raise ValueError("context needs a mapping like {mode: casa, network: [casa, null]}")
    wanted: dict[str, frozenset[str | None]] = {}
    for key, raw in arg.items():
        if key not in CONTEXT_KEYS:
            raise ValueError(f"unknown context key {key!r}: use mode, location or network")
        if isinstance(raw, list):
            if not raw:
                raise ValueError(f"context.{key} needs at least one value")
            wanted[key] = frozenset(_check_value(key, v) for v in raw)
        else:
            wanted[key] = frozenset({_check_value(key, raw)})

    def predicate(ctx: EvalContext) -> bool:
        current = ctx.extras.get("context")
        if current is None:
            return False
        return all(current.get(key) in values for key, values in wanted.items())

    return predicate


def register(registry: Registry) -> None:
    registry.register_condition_key("context", compile_context)
