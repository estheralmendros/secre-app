"""``context.yml`` parser (specs/phone-signals/prd.md section 2). Pure: text in, ``ContextConfig`` out.

Any invalid part invalidates the whole file (``SideFileError`` with the 1-based line when known). Error
messages never quote file content beyond the offending key or value names."""

from __future__ import annotations

import datetime as dt
import io
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from app.notifier import PRIORITIES
from app.rules.sidefile import SideFileError
from app.voice.normalize import fold

NAME_RE = r"^[a-z][a-z0-9-]{0,31}$"
UNKNOWN_NETWORK = "otra"

_NAME = re.compile(NAME_RE)
_TOP_KEYS = ("networks", "places", "modes", "ttl_hours", "override_max_hours")
_MODE_PRIORITIES = tuple(p for p in PRIORITIES if p != "urgent")
_TTL_KEYS = ("location", "network")
_DEFAULT_HOURS = 12


@dataclass(frozen=True)
class Network:
    ssid: str
    name: str
    location: str | None


@dataclass(frozen=True)
class Mode:
    id: str
    min_priority: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class ContextConfig:
    networks: Mapping[str, Network]
    places: frozenset[str]
    modes: Mapping[str, Mode]
    ttl: Mapping[str, dt.timedelta]
    override_max: dt.timedelta


EMPTY_CONTEXT_CONFIG = ContextConfig(
    networks={},
    places=frozenset(),
    modes={},
    ttl={k: dt.timedelta(hours=_DEFAULT_HOURS) for k in _TTL_KEYS},
    override_max=dt.timedelta(hours=_DEFAULT_HOURS),
)


def _key_line(mapping: Any, key: Any) -> int | None:
    try:
        return mapping.lc.key(key)[0] + 1
    except Exception:
        return None


def _item_line(seq: Any, index: int) -> int | None:
    try:
        return seq.lc.item(index)[0] + 1
    except Exception:
        return None


def _is_map(value: Any) -> bool:
    return isinstance(value, Mapping)


def _is_seq(value: Any) -> bool:
    return isinstance(value, list)


def _name(value: Any, what: str, line: int | None) -> str:
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        raise SideFileError(f"{what} {value!r} must match {NAME_RE}", line)
    return value


def _only_keys(mapping: Any, allowed: tuple[str, ...], what: str) -> None:
    for key in mapping:
        if key not in allowed:
            raise SideFileError(f"unknown key {key!r} in {what}", _key_line(mapping, key))


def _hours(value: Any, what: str, high: int, line: int | None) -> dt.timedelta:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= high:
        raise SideFileError(f"{what} must be an integer between 1 and {high}", line)
    return dt.timedelta(hours=value)


def _places(doc: Any) -> frozenset[str]:
    if "places" not in doc:
        return frozenset()
    seq, line = doc["places"], _key_line(doc, "places")
    if seq is None:
        return frozenset()
    if not _is_seq(seq):
        raise SideFileError("places must be a list", line)
    if len(seq) > 50:
        raise SideFileError("places: at most 50 entries", line)
    seen: set[str] = set()
    for i, item in enumerate(seq):
        iline = _item_line(seq, i)
        name = _name(item, "place", iline)
        if name in seen:
            raise SideFileError(f"duplicate place {name!r}", iline)
        seen.add(name)
    return frozenset(seen)


def _networks(doc: Any, places: frozenset[str]) -> dict[str, Network]:
    if "networks" not in doc or doc["networks"] is None:
        return {}
    seq, line = doc["networks"], _key_line(doc, "networks")
    if not _is_seq(seq):
        raise SideFileError("networks must be a list", line)
    if len(seq) > 50:
        raise SideFileError("networks: at most 50 entries", line)
    out: dict[str, Network] = {}
    for i, item in enumerate(seq):
        iline = _item_line(seq, i)
        if not _is_map(item):
            raise SideFileError("each network must be a mapping", iline)
        _only_keys(item, ("ssid", "name", "location"), "a network")
        ssid = item.get("ssid")
        if not isinstance(ssid, str) or not ssid or len(ssid.encode("utf-8")) > 32:
            raise SideFileError("network ssid must be a non-empty string of at most 32 bytes", iline)
        if "name" not in item:
            raise SideFileError("network is missing 'name'", iline)
        name = _name(item["name"], "network name", _key_line(item, "name"))
        if name == UNKNOWN_NETWORK:
            raise SideFileError(f"network name {UNKNOWN_NETWORK!r} is reserved", _key_line(item, "name"))
        location = item.get("location")
        if "location" in item and (not isinstance(location, str) or location not in places):
            raise SideFileError(
                f"network location {location!r} is not in places", _key_line(item, "location")
            )
        if ssid in out:
            raise SideFileError(f"duplicate ssid {ssid!r}", iline)
        out[ssid] = Network(ssid, name, location)
    return out


def mode_key(text: str) -> str:
    """The key under which mode ids and aliases are unique and resolved (shared with ``resolve_mode``)."""
    return " ".join(fold(text).replace("-", " ").split())


def _modes(doc: Any) -> dict[str, Mode]:
    if "modes" not in doc or doc["modes"] is None:
        return {}
    raw, line = doc["modes"], _key_line(doc, "modes")
    if not _is_map(raw):
        raise SideFileError("modes must be a mapping", line)
    if len(raw) > 20:
        raise SideFileError("modes: at most 20 entries", line)
    out: dict[str, Mode] = {}
    used: set[str] = set()

    def claim(text: str, what: str, at: int | None) -> None:
        folded = mode_key(text)
        if folded in used:
            raise SideFileError(f"duplicate mode {what} {text!r}", at)
        used.add(folded)

    for mid, body in raw.items():
        mline = _key_line(raw, mid)
        _name(mid, "mode id", mline)
        body = {} if body is None else body
        if not _is_map(body):
            raise SideFileError(f"mode {mid!r} must be a mapping", mline)
        _only_keys(body, ("min_priority", "aliases"), f"mode {mid!r}")
        prio = body.get("min_priority", "min")
        if prio not in _MODE_PRIORITIES:
            raise SideFileError(f"min_priority of {mid!r} must be one of {'|'.join(_MODE_PRIORITIES)}", mline)
        aliases = body.get("aliases", [])
        if not _is_seq(aliases):
            raise SideFileError(f"aliases of {mid!r} must be a list", mline)
        for alias in aliases:
            if not isinstance(alias, str) or not alias.strip() or len(alias) > 40:
                raise SideFileError(
                    f"aliases of {mid!r} must be non-empty strings of at most 40 chars", mline
                )
        claim(mid, "id", mline)
        for alias in aliases:
            if mode_key(alias) != mode_key(mid):  # an alias may spell its own id ("no molestar")
                claim(alias, "alias", mline)
        out[mid] = Mode(mid, prio, tuple(aliases))
    return out


def _ttl(doc: Any) -> dict[str, dt.timedelta]:
    out = dict(EMPTY_CONTEXT_CONFIG.ttl)
    if "ttl_hours" not in doc or doc["ttl_hours"] is None:
        return out
    raw, line = doc["ttl_hours"], _key_line(doc, "ttl_hours")
    if not _is_map(raw):
        raise SideFileError("ttl_hours must be a mapping", line)
    _only_keys(raw, _TTL_KEYS, "ttl_hours")
    for key in raw:
        out[key] = _hours(raw[key], f"ttl_hours.{key}", 168, _key_line(raw, key) or line)
    return out


def parse_context_config(text: str) -> ContextConfig:
    yaml = YAML(typ="rt")
    try:
        doc = yaml.load(io.StringIO(text))
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        raise SideFileError("invalid YAML", mark.line + 1 if mark else None) from None  # never quote source
    if doc is None:
        return EMPTY_CONTEXT_CONFIG
    if not _is_map(doc):
        raise SideFileError("the file must be a mapping", 1)
    _only_keys(doc, _TOP_KEYS, "the file")
    places = _places(doc)
    networks = _networks(doc, places)
    modes = _modes(doc)
    ttl = _ttl(doc)
    override = EMPTY_CONTEXT_CONFIG.override_max
    if "override_max_hours" in doc:
        override = _hours(
            doc["override_max_hours"], "override_max_hours", 72, _key_line(doc, "override_max_hours")
        )
    return ContextConfig(networks, places, modes, ttl, override)
