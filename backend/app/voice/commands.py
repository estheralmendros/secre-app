"""``commands.yml``: parsing, matching and suggestions (specs/phone-signals/prd3.md sections 3-4).

Pure: text in, ``CommandSet`` out; matching is CPU-bound and must run in a worker thread."""

from __future__ import annotations

import hashlib
import io
import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any

import regex
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from app.rules.model import ActionCall, Rule, RuleError, Trigger, node_line, parse_then
from app.rules.sidefile import SideFileError
from app.voice.normalize import Normalized, fold, fold_pattern, normalize, original_span

if TYPE_CHECKING:
    from app.rules.registry import Registry

log = logging.getLogger(__name__)

MATCH_TIMEOUT_S = 0.05  # per pattern
MATCH_BUDGET_S = 0.5  # all patterns of one utterance together
TEXT_MAX_CHARS = 500
SUGGEST_TEXT_CHARS = 200  # suggest compares only n.text[:200]
SUGGEST_MAX = 3
SUGGEST_CUTOFF = 0.6

MAX_COMMANDS = 100
ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
GROUP_RE = re.compile(r"^[a-z][a-z0-9_]*$")
RESERVED_GROUPS = frozenset({"event", "now", "rule", "context", "text"})
DESCRIPTION_MAX = 200
PATTERN_MAX = 500
EXAMPLE_MAX = 200
EXAMPLES_MAX = 10
_KEYS = ("id", "description", "pattern", "examples", "then")


@dataclass(frozen=True)
class Command:
    id: str
    description: str
    pattern: str  # as written
    compiled: Any  # regex.Pattern of fold_pattern(pattern), IGNORECASE | VERSION0
    groups: tuple[str, ...]  # named groups
    examples: tuple[str, ...]  # as written
    then: tuple[ActionCall, ...]
    rule: Rule  # synthetic Rule(id=f"voice:{id}", ...) for ActionContext


@dataclass(frozen=True)
class CommandSet:
    commands: tuple[Command, ...]  # file order = match order
    folded_examples: tuple[tuple[str, str], ...]  # (folded example, command id), for suggestions


EMPTY_COMMANDS = CommandSet((), ())


@dataclass(frozen=True)
class CommandMatch:
    command: Command
    groups: Mapping[str, str]  # every named group; "" when it did not participate


# --- parsing ------------------------------------------------------------------------------------------


def _line(node: Any, key: Any = None) -> int | None:
    return node_line(node, key)


def _fail(message: str, node: Any = None, key: Any = None) -> SideFileError:
    return SideFileError(message, _line(node, key) if node is not None else None)


def _string(cmd: Any, key: str, where: str, maximum: int, *, required: bool) -> str | None:
    if key not in cmd:
        if required:
            raise _fail(f"{where}: missing required key '{key}'", cmd)
        return None
    value = cmd[key]
    if not isinstance(value, str) or (required and not value.strip()):
        kind = "a non-empty string" if required else "a string"
        raise _fail(f"{where}.{key}: must be {kind}", cmd, key)
    if len(value) > maximum:
        raise _fail(f"{where}.{key}: must be at most {maximum} characters", cmd, key)
    return value


def _parse_command(i: int, cmd: Any, registry: Registry, seen: set[str], file_hash: str) -> Command:
    where = f"commands.{i}"
    if not isinstance(cmd, Mapping):
        raise _fail(f"{where}: each command must be a mapping", cmd)
    for key in cmd:
        if key not in _KEYS:
            raise _fail(f"{where}: unknown key '{key}'", cmd, key)

    cmd_id = _string(cmd, "id", where, 64, required=True)
    if ID_RE.fullmatch(cmd_id) is None:
        raise _fail(f"{where}.id: must match ^[a-z][a-z0-9-]{{0,63}}$", cmd, "id")
    if cmd_id in seen:
        raise _fail(f"{where}.id: duplicate id '{cmd_id}'", cmd, "id")
    seen.add(cmd_id)
    description = _string(cmd, "description", where, DESCRIPTION_MAX, required=False) or ""
    pattern = _string(cmd, "pattern", where, PATTERN_MAX, required=True)
    try:
        compiled = regex.compile(fold_pattern(pattern), regex.IGNORECASE | regex.VERSION0)
    except (regex.error, ValueError, OverflowError) as exc:
        raise _fail(f"{where}.pattern: invalid regular expression ({exc})", cmd, "pattern") from None
    groups = tuple(sorted(compiled.groupindex, key=compiled.groupindex.get))
    for name in groups:
        if GROUP_RE.fullmatch(name) is None or name in RESERVED_GROUPS:
            raise _fail(f"{where}.pattern: invalid group name '{name}'", cmd, "pattern")

    if "examples" not in cmd:
        raise _fail(f"{where}: missing required key 'examples'", cmd)
    examples = cmd["examples"]
    if not isinstance(examples, list) or not 1 <= len(examples) <= EXAMPLES_MAX:
        raise _fail(f"{where}.examples: must be a list of 1 to {EXAMPLES_MAX} strings", cmd, "examples")
    for j, example in enumerate(examples):
        ewhere = f"{where}.examples.{j}"
        if not isinstance(example, str) or not example.strip():
            raise _fail(f"{ewhere}: must be a non-empty string", examples, j)
        if len(example) > EXAMPLE_MAX:
            raise _fail(f"{ewhere}: must be at most {EXAMPLE_MAX} characters", examples, j)
        try:
            ok = compiled.fullmatch(normalize(example).text, timeout=MATCH_TIMEOUT_S) is not None
        except TimeoutError:
            ok = False
        if not ok:
            raise _fail(f"{ewhere}: el ejemplo «{example}» no encaja con su propio patrón", examples, j)

    if "then" not in cmd:
        raise _fail(f"{where}: missing required key 'then'", cmd)
    try:
        then = parse_then(cmd, registry)
    except RuleError as exc:
        path = f"{where}.{exc.path}" if exc.path else where
        raise SideFileError(f"{path}: {exc.message}", exc.line) from None

    rule = Rule(
        id=f"voice:{cmd_id}",
        description=description,
        enabled=True,
        dry_run=False,
        priority=0,
        stop=False,
        when=Trigger("voice.command", {}, lambda e: False),
        condition=None,
        then=then,
        source_file="commands.yml",
        source_hash=file_hash,
    )
    return Command(
        id=cmd_id,
        description=description,
        pattern=pattern,
        compiled=compiled,
        groups=groups,
        examples=tuple(examples),
        then=then,
        rule=rule,
    )


def parse_commands(text: str, registry: Registry) -> CommandSet:
    yaml = YAML(typ="rt")
    yaml.allow_duplicate_keys = False
    try:
        doc = yaml.load(io.StringIO(text))
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        raise SideFileError("invalid YAML", mark.line + 1 if mark else None) from None  # never quote source
    if doc is None:
        return EMPTY_COMMANDS
    if not isinstance(doc, Mapping):
        raise SideFileError("the file must be a mapping", 1)
    for key in doc:
        if key != "commands":
            raise _fail(f"unknown key '{key}'", doc, key)
    items = doc.get("commands")
    if items is None and "commands" not in doc:
        return EMPTY_COMMANDS
    if not isinstance(items, list):
        raise _fail("commands: must be a list", doc, "commands")
    if len(items) > MAX_COMMANDS:
        raise _fail(f"commands: at most {MAX_COMMANDS} commands", doc, "commands")

    file_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    seen: set[str] = set()
    commands = tuple(_parse_command(i, item, registry, seen, file_hash) for i, item in enumerate(items))
    folded = tuple((fold(ex), c.id) for c in commands for ex in c.examples)
    return CommandSet(commands, folded)


# --- matching -----------------------------------------------------------------------------------------


def match_command(
    commands: CommandSet, n: Normalized, *, monotonic: Callable[[], float] = time.monotonic
) -> CommandMatch | None:
    start = monotonic()
    last = None
    for command in commands.commands:
        left = MATCH_BUDGET_S - (monotonic() - start)
        if left <= 0:
            log.warning("match budget exhausted after %s", last or "start")
            return None
        last = command.id
        try:
            m = command.compiled.fullmatch(n.text, timeout=min(MATCH_TIMEOUT_S, left), concurrent=True)
        except TimeoutError:
            log.warning("voice pattern timed out command=%s", command.id)
            continue
        if m is None:
            continue
        groups = {}
        for name in command.groups:
            s, e = m.span(name)
            groups[name] = original_span(n, s, e) if s >= 0 else ""
        return CommandMatch(command, groups)
    return None


def suggest(commands: CommandSet, n: Normalized) -> tuple[str, ...]:
    q = n.text[:SUGGEST_TEXT_CHARS]
    if not q or not commands.folded_examples:
        return ()
    written = [ex for c in commands.commands for ex in c.examples]
    matcher = SequenceMatcher()
    matcher.set_seq2(q)
    best: dict[str, tuple[float, int]] = {}  # command id -> (ratio, example index)
    for idx, (folded, cmd_id) in enumerate(commands.folded_examples):
        matcher.set_seq1(folded)
        if matcher.real_quick_ratio() < SUGGEST_CUTOFF or matcher.quick_ratio() < SUGGEST_CUTOFF:
            continue
        ratio = matcher.ratio()
        if ratio >= SUGGEST_CUTOFF and (cmd_id not in best or ratio > best[cmd_id][0]):
            best[cmd_id] = (ratio, idx)
    ranked = sorted(best.values(), key=lambda t: -t[0])[:SUGGEST_MAX]
    return tuple(written[idx] for _, idx in ranked)
