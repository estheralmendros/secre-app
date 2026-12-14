"""Rules plugin for the phone context: condition key ``context`` and the ``context`` provider
(specs/phone-signals/prd2.md sections 1.1 and 1.2) and the mode actions ``context.set_mode`` and
``context.clear_override`` (prd4.md section 5)."""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.context.config import NAME_RE, ContextConfig
from app.context.state import ContextError
from app.relative_dates import DateParseError, parse_until
from app.rules.actions import ActionError
from app.rules.model import RuleError
from app.rules.registry import ActionContext, EvalContext
from app.timeutil import MADRID, iso_utc
from app.voice.normalize import fold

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


# ---- actions ---------------------------------------------------------------------------------------

_SET_KEYS = ("mode", "until", "manual")
_WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def _key(text: str) -> str:
    return " ".join(fold(text).replace("-", " ").split())


def resolve_mode(config: ContextConfig, text: str) -> str | None:
    """The mode id whose folded id or alias equals the folded ``text`` (``-`` read as a space)."""
    wanted = _key(text)
    if not wanted:
        return None
    for mode in config.modes.values():
        if wanted in (_key(mode.id), *(_key(a) for a in mode.aliases)):
            return mode.id
    return None


def mode_display(config: ContextConfig, mode_id: str) -> str:
    mode = config.modes.get(mode_id)
    return mode.aliases[0] if mode is not None and mode.aliases else mode_id


def origin_for(rule_id: str) -> str:
    return rule_id if rule_id.startswith("voice:") else f"rule:{rule_id}"


def _validate_set_mode(params: Any) -> None:
    if not isinstance(params, Mapping):
        raise RuleError("context.set_mode needs a mapping like {mode: no-molestar}")
    for key in params:
        if key not in _SET_KEYS:
            raise RuleError(f"unknown context.set_mode key '{key}'")
    mode = params.get("mode")
    if not isinstance(mode, str) or not mode.strip():
        raise RuleError("context.set_mode needs a non-empty string 'mode'")
    if "manual" in params and not isinstance(params["manual"], bool):
        raise RuleError("context.set_mode 'manual' must be true or false")
    if "until" in params:
        if not isinstance(params["until"], str):
            raise RuleError("context.set_mode 'until' must be a string")
        if params.get("manual") is not True:
            raise RuleError("context.set_mode: 'until' needs manual: true")


def _validate_clear(params: Any) -> None:
    if not isinstance(params, Mapping):
        raise RuleError("context.clear_override takes no parameters: use {}")
    for key in params:
        raise RuleError(f"unknown context.clear_override key '{key}'")


def _service(ctx: ActionContext):
    service = ctx.services.get("context")
    if service is None:
        raise ActionError("context disabled")
    return service


def _slot(ctx: ActionContext):
    return ctx.db_slot if ctx.db_slot is not None else contextlib.nullcontext


async def _say(ctx: ActionContext, body: str) -> None:
    # bypass_mode: the answer to a spoken command must not be hidden by the mode it just set
    await ctx.notifier.notify(
        "Modo", body, "default", ["crescent_moon"], None, rule=ctx.rule.id, bypass_mode=True
    )


def _parse_until(text: str, now: datetime) -> datetime | None:
    text = text.strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        parsed = None
    if parsed is not None and parsed.tzinfo is not None:
        return parsed.astimezone(dt.UTC)
    return parse_until(text, now)


def _until_phrase(until: datetime, now: datetime) -> str:
    local, today = until.astimezone(MADRID), now.astimezone(MADRID).date()
    clock = f"las {local:%H:%M}"
    if local.date() == today:
        return f"hasta {clock}"
    if local.date() == today + dt.timedelta(days=1):
        return f"hasta mañana a {clock}"
    return f"hasta el {_WEEKDAYS[local.weekday()]} {local.day} a {clock}"


async def set_mode_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    service = _service(ctx)
    manual = params.get("manual") is True
    config = service.config
    text = str(params["mode"]).strip()
    mode = resolve_mode(config, text)
    if mode is None:
        if manual:
            known = ", ".join(mode_display(config, m) for m in config.modes) or "ninguno"
            await _say(ctx, f"No conozco el modo «{text}». Modos: {known}.")
        raise ActionError(f"unknown mode: {text}")
    until = None
    try:
        if manual and params.get("until"):
            until = _parse_until(str(params["until"]), ctx.now)
        result = await service.set_mode(
            mode,
            manual=manual,
            until=until,
            origin=origin_for(ctx.rule.id),
            device_id=ctx.event.device_id,
            db_slot=_slot(ctx),
        )
    except (DateParseError, ContextError) as exc:
        message = exc.message if isinstance(exc, DateParseError) else str(exc)
        if manual:
            await _say(ctx, message)
        raise ActionError(message) from exc
    if manual:
        body = f"Modo {mode_display(config, mode)} {_until_phrase(result.until, ctx.now)}"
        if result.capped:
            body += f" (máximo {int(config.override_max.total_seconds() // 3600)} h)"
        await _say(ctx, body + ".")
    return {
        "mode": mode,
        "manual": manual,
        "until": iso_utc(result.until) if result.until is not None else None,
        "capped": result.capped,
        "changed": bool(result.changes),
    }


async def clear_override_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    service = _service(ctx)
    had_override = service.snapshot(ctx.now).mode.override is not None
    result = await service.clear_override(
        origin=origin_for(ctx.rule.id), device_id=ctx.event.device_id, db_slot=_slot(ctx)
    )
    value = result.snapshot.mode.value
    shown = None if value is None else mode_display(service.config, value)
    if had_override:
        body = "Modo automático (ningún modo fijado)." if shown is None else f"Modo automático: {shown}."
    else:
        body = "No había ningún modo manual activo." + ("" if shown is None else f" Modo actual: {shown}.")
    await _say(ctx, body)
    return {"cleared": had_override, "mode": value}


def register(registry: Registry) -> None:
    registry.register_condition_key("context", compile_context)
    registry.register_action("context.set_mode", _validate_set_mode, set_mode_execute, 5)
    registry.register_action("context.clear_override", _validate_clear, clear_override_execute, 5)
