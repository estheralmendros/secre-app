"""Rule grammar: parse a YAML document into a validated, compiled ``Rule`` (prd2 section 1)."""

from __future__ import annotations

import hashlib
import io
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from app.bus import Event, is_valid_event_type

if TYPE_CHECKING:
    from app.rules.conditions import Predicate
    from app.rules.registry import Registry

RULE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
DESCRIPTION_MAX = 500
PRIORITY_MIN, PRIORITY_MAX = -1000, 1000
_TOP_KEYS = {"id", "description", "enabled", "dry_run", "priority", "stop", "when", "if", "then"}


class RuleError(Exception):
    """An invalid rule. ``path`` is a dotted location ("then.0.notify"), ``line`` is 1-based when known."""

    def __init__(self, message: str, path: str | None = None, line: int | None = None):
        super().__init__(message)
        self.message = message
        self.path = path
        self.line = line

    def locate(self, path: str | None, line: int | None) -> RuleError:
        """Fill in the location when the raiser did not know it."""
        if self.path is None:
            self.path = path
        if self.line is None:
            self.line = line
        return self


@dataclass(frozen=True)
class Trigger:
    name: str
    params: Mapping[str, Any]
    matches: Callable[[Event], bool]


@dataclass(frozen=True)
class ActionCall:
    name: str
    params: Any  # as written
    compiled: Any = field(default=None, compare=False, repr=False)  # templates.compile_params(params)


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    enabled: bool
    dry_run: bool
    priority: int
    stop: bool
    when: Trigger
    condition: Predicate | None
    then: tuple[ActionCall, ...]
    source_file: str
    source_hash: str


# --- helpers ----------------------------------------------------------------------------------------


def node_line(node: Any, key: Any = None) -> int | None:
    """1-based line of a ruamel mapping key / sequence index, or of the node itself."""
    lc = getattr(node, "lc", None)
    if lc is None:
        return None
    try:
        if key is None:
            return lc.line + 1
        if isinstance(node, Mapping):
            return lc.key(key)[0] + 1
        return lc.item(key)[0] + 1
    except (KeyError, IndexError, TypeError, AttributeError):
        line = getattr(lc, "line", None)
        return line + 1 if line is not None else None


def to_plain(node: Any) -> Any:
    """Convert ruamel round-trip containers/scalars into plain Python values."""
    if isinstance(node, Mapping):
        return {str(k): to_plain(v) for k, v in node.items()}
    if isinstance(node, list):
        return [to_plain(v) for v in node]
    if isinstance(node, bool):
        return bool(node)
    if isinstance(node, int):
        return int(node)
    if isinstance(node, float):
        return float(node)
    if isinstance(node, str):
        return str(node)
    return node


def _err(message: str, path: str, node: Any = None, key: Any = None) -> RuleError:
    return RuleError(message, path, node_line(node, key) if node is not None else None)


def _load_yaml(text: str) -> Any:
    yaml = YAML(typ="rt")
    yaml.allow_duplicate_keys = False
    try:
        return yaml.load(io.StringIO(text))
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = mark.line + 1 if mark is not None else None
        problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        raise RuleError(f"invalid YAML: {problem}", None, line) from None


def _typed(doc: Mapping, key: str, default: Any, types: tuple[type, ...], label: str) -> Any:
    if key not in doc:
        return default
    value = doc[key]
    ok = isinstance(value, types) and not (bool not in types and isinstance(value, bool))
    if not ok:
        raise _err(f"'{key}' must be {label}", key, doc, key)
    return value


def _parse_trigger(doc: Mapping, rule_id: str, registry: Registry) -> Trigger:
    when = doc["when"]
    if isinstance(when, str):
        name, raw_params = str(when), None
        if not is_valid_event_type(name) and registry.get_trigger(name) is None:
            raise _err(f"'when' is not a valid event type: {name!r}", "when", doc, "when")
        spec = registry.get_trigger(name)
        try:
            params = dict(spec.validate({})) if spec and spec.validate else {}
        except (RuleError, ValueError, TypeError):
            raise _err(
                f"trigger '{name}' needs parameters: use the mapping form", "when", doc, "when"
            ) from None
    elif isinstance(when, Mapping):
        if len(when) != 1:
            raise _err("'when' mapping must have exactly one trigger", "when", doc, "when")
        name = str(next(iter(when)))
        spec = registry.get_trigger(name)
        if spec is None:
            raise _err(f"unknown trigger '{name}'", f"when.{name}", when, name)
        raw_params = when[name]
        if raw_params is None:
            raw_params = {}
        if not isinstance(raw_params, Mapping):
            raise _err(f"parameters of trigger '{name}' must be a mapping", f"when.{name}", when, name)
        try:
            plain = to_plain(raw_params)
            params = dict(spec.validate(plain)) if spec.validate else plain
        except RuleError as exc:
            raise exc.locate(f"when.{name}", node_line(when, name)) from None
        except (ValueError, TypeError) as exc:
            raise _err(f"invalid parameters of trigger '{name}': {exc}", f"when.{name}", when, name) from None
    else:
        raise _err("'when' must be an event type or a {trigger: params} mapping", "when", doc, "when")

    matcher = spec.match if spec is not None else None
    frozen_params = params

    def matches(event: Event) -> bool:
        if matcher is None:
            return event.type == name
        return matcher(event, frozen_params, rule_id)

    return Trigger(name=name, params=params, matches=matches)


def _parse_then(doc: Mapping, registry: Registry) -> tuple[ActionCall, ...]:
    from app.rules import templates

    then = doc["then"]
    if not isinstance(then, list) or not then:
        raise _err("'then' must be a non-empty list of actions", "then", doc, "then")
    calls: list[ActionCall] = []
    for i, item in enumerate(then):
        path = f"then.{i}"
        if not isinstance(item, Mapping) or len(item) != 1:
            raise _err("each action must be a mapping with a single key", path, then, i)
        name = str(next(iter(item)))
        spec = registry.get_action(name)
        if spec is None:
            raise _err(f"unknown action '{name}'", f"{path}.{name}", item, name)
        params = to_plain(item[name])
        try:
            spec.validate(params)
            compiled = templates.compile_params(params, f"{path}.{name}")
        except RuleError as exc:
            raise exc.locate(f"{path}.{name}", node_line(item, name)) from None
        except (ValueError, TypeError) as exc:
            raise _err(
                f"invalid parameters of action '{name}': {exc}", f"{path}.{name}", item, name
            ) from None
        calls.append(ActionCall(name=name, params=params, compiled=compiled))
    return tuple(calls)


def parse_rule(text: str, filename: str, registry: Registry) -> Rule:
    """Parse and validate one rule file. ``filename`` is the file name (stem must equal ``id``)."""
    from app.rules import conditions

    doc = _load_yaml(text)
    if not isinstance(doc, Mapping):
        raise RuleError("a rule must be a YAML mapping", None, 1)
    unknown = [k for k in doc if k not in _TOP_KEYS]
    if unknown:
        raise _err(f"unknown key '{unknown[0]}'", str(unknown[0]), doc, unknown[0])

    rule_id = doc.get("id")
    if "id" not in doc:
        raise RuleError("missing required key 'id'", "id", 1)
    if not isinstance(rule_id, str) or RULE_ID_RE.fullmatch(rule_id) is None:
        raise _err("'id' must match ^[a-z0-9][a-z0-9-]{0,63}$", "id", doc, "id")
    stem = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    stem = stem[:-4] if stem.endswith(".yml") else stem
    if stem != rule_id:
        raise _err(f"id '{rule_id}' does not match file name '{stem}.yml'", "id", doc, "id")

    description = _typed(doc, "description", "", (str,), "a string")
    if len(description) > DESCRIPTION_MAX:
        raise _err(
            f"'description' must be at most {DESCRIPTION_MAX} characters", "description", doc, "description"
        )
    enabled = _typed(doc, "enabled", True, (bool,), "a boolean")
    dry_run = _typed(doc, "dry_run", False, (bool,), "a boolean")
    stop = _typed(doc, "stop", False, (bool,), "a boolean")
    priority = _typed(doc, "priority", 0, (int,), "an integer")
    if not PRIORITY_MIN <= priority <= PRIORITY_MAX:
        raise _err(
            f"'priority' must be between {PRIORITY_MIN} and {PRIORITY_MAX}", "priority", doc, "priority"
        )

    for required in ("when", "then"):
        if required not in doc:
            raise RuleError(f"missing required key '{required}'", required, 1)

    when = _parse_trigger(doc, rule_id, registry)
    condition = conditions.compile_condition(doc["if"], registry, "if", doc, "if") if "if" in doc else None
    then = _parse_then(doc, registry)

    return Rule(
        id=rule_id,
        description=str(description),
        enabled=bool(enabled),
        dry_run=bool(dry_run),
        priority=int(priority),
        stop=bool(stop),
        when=when,
        condition=condition,
        then=then,
        source_file=filename,
        source_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )
