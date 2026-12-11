"""Compile the ``if:`` tree into a predicate ``(event, ctx) -> bool`` (prd2 section 1)."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

import regex

from app.bus import Event
from app.rules.model import RuleError, node_line, to_plain
from app.rules.registry import DAY_NAMES, EvalContext
from app.timeutil import MADRID

if TYPE_CHECKING:
    from app.rules.registry import Registry

Predicate = Callable[[Event, EvalContext], bool]

MATCH_TIMEOUT_S = 0.05  # read at call time: tests patch this module attribute
MATCH_MAX_CHARS = 4096
REGEX_MAX_LEN = 500
_LIST_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class ConditionError(Exception):
    """A condition failed at evaluation time (e.g. regex timeout). ``str()`` is the message alone."""

    def __init__(self, message: str, path: str | None = None, timeout: bool = False):
        super().__init__(message)
        self.path = path
        self.timeout = timeout


# --- field values -----------------------------------------------------------------------------------

_MISSING = object()


def resolve_path(data: Any, segments: tuple[str, ...]) -> Any:
    cur = data
    for seg in segments:
        if isinstance(cur, Mapping):
            cur = cur.get(seg, _MISSING)
        elif isinstance(cur, list) and seg.isascii() and seg.isdigit():
            i = int(seg)
            cur = cur[i] if i < len(cur) else _MISSING
        else:
            return _MISSING
        if cur is _MISSING:
            return _MISSING
    return cur


def _scalar(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, bool | int | float):
        return str(value)
    return None


def _values(raw: Any) -> list[str]:
    """Strings to test: a scalar, or every scalar of a list. Mappings and null never match."""
    if raw is _MISSING or raw is None:
        return []
    if isinstance(raw, list):
        return [s for s in (_scalar(v) for v in raw) if s is not None]
    s = _scalar(raw)
    return [] if s is None else [s]


# --- compiler ---------------------------------------------------------------------------------------


def _fail(message: str, path: str, parent: Any, key: Any) -> RuleError:
    return RuleError(message, path, node_line(parent, key) if parent is not None else None)


def compile_condition(
    node: Any, registry: Registry, path: str, parent: Any = None, key: Any = None
) -> Predicate:
    """Compile one condition node. ``parent``/``key`` locate it in the YAML for error lines."""
    if not isinstance(node, Mapping) or len(node) != 1:
        raise _fail("a condition must be a mapping with exactly one key", path, parent or node, key)
    name = str(next(iter(node)))
    arg = node[name]
    here = f"{path}.{name}"

    if name in ("all", "any"):
        if not isinstance(arg, list) or not arg:
            raise _fail(f"'{name}' needs a non-empty list", here, node, name)
        children = [compile_condition(c, registry, f"{here}.{i}", arg, i) for i, c in enumerate(arg)]
        if name == "all":
            return lambda ev, ctx: all(c(ev, ctx) for c in children)
        return lambda ev, ctx: any(c(ev, ctx) for c in children)
    if name == "not":
        child = compile_condition(arg, registry, here, node, name)
        return lambda ev, ctx: not child(ev, ctx)

    key_compiler = registry.get_condition_key(name)
    if key_compiler is not None:
        try:
            pred = key_compiler(to_plain(arg))
        except RuleError as exc:
            raise exc.locate(here, node_line(node, name)) from None
        except (ValueError, TypeError) as exc:
            raise _fail(str(exc), here, node, name) from None
        return lambda ev, ctx: pred(ctx)

    return _compile_field(name, arg, registry, here, node)


def _compile_field(name: str, arg: Any, registry: Registry, here: str, node: Any) -> Predicate:
    segments = tuple(name.split("."))
    if any(not s for s in segments):
        raise _fail(f"invalid field path '{name}'", here, node, name)
    if not isinstance(arg, Mapping) or len(arg) != 1:
        raise _fail(
            f"field '{name}' needs a mapping with exactly one operator",
            here,
            arg if isinstance(arg, Mapping) else node,
            None if isinstance(arg, Mapping) else name,
        )
    op = str(next(iter(arg)))
    compiler = registry.get_operator(op)
    if compiler is None:
        raise _fail(f"unknown operator '{op}'", f"{here}.{op}", arg, op)
    try:
        op_pred = compiler(to_plain(arg[op]))
    except RuleError as exc:
        raise exc.locate(f"{here}.{op}", node_line(arg, op)) from None
    except (ValueError, TypeError) as exc:
        raise _fail(str(exc), f"{here}.{op}", arg, op) from None

    def field_node(event: Event, ctx: EvalContext) -> bool:
        values = _values(resolve_path(event.data, segments))
        try:
            return any(op_pred(v, ctx) for v in values)
        except TimeoutError:
            raise ConditionError(
                f"regex timeout ({MATCH_TIMEOUT_S * 1000:g} ms) on {name}", path=name, timeout=True
            ) from None

    return field_node


# --- built-in operators -----------------------------------------------------------------------------


def compile_in_list(arg: Any) -> Callable[[str, EvalContext], bool]:
    if not isinstance(arg, str) or _LIST_NAME_RE.fullmatch(arg) is None:
        raise ValueError("in_list needs a list name matching ^[a-z0-9][a-z0-9_-]{0,31}$")
    return lambda value, ctx: value.casefold() in ctx.lists.get(arg, frozenset())


def compile_matches(arg: Any) -> Callable[[str, EvalContext], bool]:
    if not isinstance(arg, str) or not arg:
        raise ValueError("matches needs a regular expression string")
    if len(arg) > REGEX_MAX_LEN:
        raise ValueError(f"regular expression longer than {REGEX_MAX_LEN} characters")
    try:
        compiled = regex.compile(arg, regex.VERSION0)
    except (regex.error, ValueError) as exc:
        raise ValueError(f"invalid regular expression: {exc}") from None

    def predicate(value: str, ctx: EvalContext) -> bool:
        return compiled.search(value[:MATCH_MAX_CHARS], timeout=MATCH_TIMEOUT_S, concurrent=True) is not None

    return predicate


def compile_contains_any(arg: Any) -> Callable[[str, EvalContext], bool]:
    if not isinstance(arg, list) or not arg or not all(isinstance(s, str) and s for s in arg):
        raise ValueError("contains_any needs a non-empty list of non-empty strings")
    needles = tuple(s.casefold() for s in arg)
    return lambda value, ctx: any(n in value.casefold() for n in needles)


# --- built-in condition keys: time and day ----------------------------------------------------------


def _minutes(text: Any) -> int:
    m = _HHMM_RE.fullmatch(text) if isinstance(text, str) else None
    if m is None:
        raise ValueError(f'invalid time {text!r}: use "HH:MM"')
    return int(m.group(1)) * 60 + int(m.group(2))


def compile_time(arg: Any) -> Callable[[EvalContext], bool]:
    if not isinstance(arg, Mapping) or set(arg) != {"between"}:
        raise ValueError('time needs {between: ["HH:MM", "HH:MM"]}')
    pair = arg["between"]
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError("time.between needs exactly two values")
    start, end = _minutes(pair[0]), _minutes(pair[1])
    if start == end:
        raise ValueError("time.between start and end must differ")

    def predicate(ctx: EvalContext) -> bool:
        now = ctx.now.astimezone(MADRID)
        t = now.hour * 60 + now.minute
        return start <= t < end if start < end else (t >= start or t < end)

    return predicate


def _expand_days(item: Any) -> set[int]:
    if not isinstance(item, str):
        raise ValueError(f"invalid day {item!r}")
    first, sep, last = item.partition("..")
    for d in (first, last) if sep else (first,):
        if d not in DAY_NAMES:
            raise ValueError(f"invalid day {d!r}: use mon..sun")
    a = DAY_NAMES.index(first)
    if not sep:
        return {a}
    b = DAY_NAMES.index(last)
    return {(a + i) % 7 for i in range((b - a) % 7 + 1)}


def compile_day(arg: Any) -> Callable[[EvalContext], bool]:
    if not isinstance(arg, Mapping) or set(arg) != {"in"}:
        raise ValueError("day needs {in: [day, ...]}")
    items = arg["in"]
    if not isinstance(items, list) or not items:
        raise ValueError("day.in needs a non-empty list")
    days: set[int] = set()
    for item in items:
        days |= _expand_days(item)
    return lambda ctx: ctx.now.astimezone(MADRID).weekday() in days


def register_builtins(registry: Registry) -> None:
    registry.register_condition("in_list", compile_in_list)
    registry.register_condition("matches", compile_matches)
    registry.register_condition("contains_any", compile_contains_any)
    registry.register_condition_key("time", compile_time)
    registry.register_condition_key("day", compile_day)
