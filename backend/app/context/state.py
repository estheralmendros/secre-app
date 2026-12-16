"""Pure context state semantics (specs/phone-signals/prd.md section 4): effective values, staleness,
event and mode planning, diffs. No I/O; ``now`` is always a parameter."""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from app.bus import Event
from app.context.config import EMPTY_CONTEXT_CONFIG, UNKNOWN_NETWORK, ContextConfig

log = logging.getLogger(__name__)

MAX_NAME_LEN = 64
_VARS: tuple[Literal["mode", "location", "network"], ...] = ("mode", "location", "network")
STATE_EVENT_TYPES = frozenset({"context.wifi_connected", "context.geofence_enter", "context.geofence_exit"})

__all__ = [
    "EMPTY_CONTEXT_CONFIG",
    "ContextChange",
    "ContextError",
    "ContextSnapshot",
    "KeyState",
    "ModeState",
    "StateRow",
    "Write",
    "diff",
    "effective",
    "plan_auto_mode",
    "plan_clear_override",
    "plan_event",
    "plan_manual_mode",
]


@dataclass(frozen=True)
class StateRow:
    key: str
    value: str | None
    set_at: dt.datetime
    expires_at: dt.datetime | None
    device_id: int | None
    origin: str


@dataclass(frozen=True)
class KeyState:  # location / network
    value: str | None  # effective: None when unknown, stale or left
    last_value: str | None  # stored value, shown even when stale
    stale: bool  # expires_at <= now
    set_at: dt.datetime | None
    expires_at: dt.datetime | None
    device_id: int | None
    origin: str | None


@dataclass(frozen=True)
class ModeState:
    value: str | None
    source: Literal["auto", "manual"] | None
    auto: StateRow | None  # last automatic mode
    override: StateRow | None  # active override only
    min_priority: str  # of the effective mode; "min" when no mode or unknown mode id


@dataclass(frozen=True)
class ContextSnapshot:
    location: KeyState
    network: KeyState
    mode: ModeState

    def as_vars(self) -> dict[str, str | None]:
        return {"mode": self.mode.value, "location": self.location.value, "network": self.network.value}


@dataclass(frozen=True)
class Write:
    """A planned row change; ``delete=True`` removes the row."""

    key: str
    value: str | None
    expires_at: dt.datetime | None
    delete: bool = False


@dataclass(frozen=True)
class ContextChange:
    key: Literal["mode", "location", "network"]
    old: str | None
    new: str | None


class ContextError(ValueError):
    """A rejected mode write; the message is Spanish and user-facing."""


def _key_state(row: StateRow | None, now: dt.datetime) -> KeyState:
    if row is None:
        return KeyState(None, None, False, None, None, None, None)
    stale = row.expires_at is not None and row.expires_at <= now
    return KeyState(
        None if stale else row.value, row.value, stale, row.set_at, row.expires_at, row.device_id, row.origin
    )


def effective(rows: Mapping[str, StateRow], config: ContextConfig, now: dt.datetime) -> ContextSnapshot:
    auto = rows.get("mode_auto")
    manual = rows.get("mode_manual")
    override = (
        manual if manual is not None and (manual.expires_at is None or now < manual.expires_at) else None
    )
    if override is not None:
        value, source = override.value, "manual"
    elif auto is not None:
        value, source = auto.value, "auto"
    else:
        value, source = None, None
    mode = config.modes.get(value) if value is not None else None
    mode_state = ModeState(value, source, auto, override, mode.min_priority if mode else "min")
    return ContextSnapshot(
        _key_state(rows.get("location"), now), _key_state(rows.get("network"), now), mode_state
    )


def _text(data: Mapping, field: str, event_type: str) -> str | None:
    value = data.get(field)
    if not isinstance(value, str) or not value or len(value) > MAX_NAME_LEN:
        log.warning(
            "%s ignored: %r is missing, not a string, or longer than %d", event_type, field, MAX_NAME_LEN
        )
        return None
    return value


def plan_event(
    event: Event, rows: Mapping[str, StateRow], config: ContextConfig, now: dt.datetime
) -> list[Write]:
    if event.type == "context.wifi_connected":
        ssid = _text(event.data, "ssid", event.type)
        if ssid is None:
            return []
        net_expiry = now + config.ttl["network"]
        network = config.networks.get(ssid)
        if network is None:
            return [Write("network", UNKNOWN_NETWORK, net_expiry)]
        writes = [Write("network", network.name, net_expiry)]
        if network.location is not None:
            writes.append(Write("location", network.location, now + config.ttl["location"]))
        return writes
    if event.type == "context.geofence_enter":
        place = _text(event.data, "place", event.type)
        if place is None:
            return []
        if place not in config.places:
            log.warning("context.geofence_enter: unknown place %r", place)
            return []
        return [Write("location", place, now + config.ttl["location"])]
    if event.type == "context.geofence_exit":
        place = _text(event.data, "place", event.type)
        current = rows.get("location")
        if place is None or current is None or current.value != place:
            return []
        return [Write("location", None, None)]
    return []


def _check_mode(mode: str, config: ContextConfig) -> None:
    if mode not in config.modes:
        known = ", ".join(config.modes) or "ninguno"
        raise ContextError(f"No conozco el modo «{mode}». Modos: {known}.")


def plan_auto_mode(
    mode: str,
    config: ContextConfig,
    rows: Mapping[str, StateRow] | None = None,
    now: dt.datetime | None = None,
) -> list[Write]:
    """Upsert ``mode_auto``. With ``rows`` and ``now`` an expired override is deleted too."""
    _check_mode(mode, config)
    writes = [Write("mode_auto", mode, None)]
    manual = (rows or {}).get("mode_manual")
    if manual is not None and now is not None and manual.expires_at is not None and manual.expires_at <= now:
        writes.append(Write("mode_manual", None, None, delete=True))
    return writes


def plan_manual_mode(
    mode: str, until: dt.datetime | None, config: ContextConfig, now: dt.datetime
) -> tuple[list[Write], dt.datetime, bool]:
    _check_mode(mode, config)
    if until is not None and until <= now:
        raise ContextError("La hora indicada ya ha pasado.")
    cap = now + config.override_max
    effective_until = cap if until is None else min(until, cap)
    capped = until is not None and until > cap
    return [Write("mode_manual", mode, effective_until)], effective_until, capped


def plan_clear_override(rows: Mapping[str, StateRow], now: dt.datetime) -> list[Write]:
    manual = rows.get("mode_manual")
    if manual is None or (manual.expires_at is not None and manual.expires_at <= now):
        return []
    return [Write("mode_manual", None, None, delete=True)]


def diff(before: ContextSnapshot, after: ContextSnapshot) -> list[ContextChange]:
    old, new = before.as_vars(), after.as_vars()
    return [ContextChange(k, old[k], new[k]) for k in _VARS if old[k] != new[k]]
