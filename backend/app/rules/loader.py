"""Rules directory: full idempotent rescans, atomic comment-preserving writes, seeding, watching.

Thread affinity (prd2 section 4): ``reload``/``write_rule``/``set_enabled``/``start`` do blocking file I/O
under a ``threading.Lock`` and must never run on the event loop thread; they raise ``RuntimeError`` there.
``on_change`` is called from the calling (non-loop) thread, while holding the lock."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import io
import logging
import os
import re
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from app.config import REPO_DIR
from app.rules.model import RULE_ID_RE, Rule, RuleError, parse_rule
from app.rules.registry import Registry

log = logging.getLogger(__name__)

WATCH_RETRY_S = 5.0

DEBOUNCE_MS = 500
EXAMPLE_DIR = REPO_DIR / "rules.example"
# Side files that live in the rules dir but are not rules (app/rules/sidefile.py).
RESERVED_FILES = frozenset({"context.yml", "commands.yml"})


@dataclass(frozen=True)
class LoadError:
    file: str
    error: str
    line: int | None
    source: str


@dataclass(frozen=True)
class RuleSet:
    """Immutable snapshot, swapped atomically. ``sources`` maps rule id -> file text (valid rules only)."""

    rules: tuple[Rule, ...] = ()
    errors: tuple[LoadError, ...] = ()
    sources: Mapping[str, str] = dataclasses.field(default_factory=dict)


class RuleNotFound(LookupError):
    """No valid rule with that id."""


class RuleWriter(Protocol):
    def set_enabled(self, rule_id: str, enabled: bool) -> Rule: ...


def _assert_off_loop(what: str) -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError(f"RuleStore.{what} does blocking I/O and must not be called on the event loop thread")


def _fsync_dir(path: Path) -> None:
    """Persist a rename. Directories cannot be opened on Windows: skipped there."""
    if os.name == "nt":
        return
    with contextlib.suppress(OSError):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic_write(path: Path, data: bytes) -> None:
    """tmp file in the same dir + flush + fsync + os.replace + dir fsync: old or new content, never a mix."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    _fsync_dir(path.parent)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_SEQ_ITEM_RE = re.compile(r"^( *)- ", re.MULTILINE)


def _yaml(text: str) -> YAML:
    """Round-trip YAML whose sequence indentation follows the file's own style (``  - x`` or ``- x``)."""
    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.width = 4096
    m = _SEQ_ITEM_RE.search(text)
    offset = len(m.group(1)) if m else 2
    y.indent(mapping=max(offset, 2), sequence=offset + 2, offset=offset)
    return y


class RuleStore:
    def __init__(
        self,
        rules_dir: Path,
        registry: Registry,
        on_change: Callable[[RuleSet], None],
        *,
        debounce_ms: int = DEBOUNCE_MS,
        example_dir: Path | None = None,
    ):
        self.rules_dir = Path(rules_dir)
        self._registry = registry
        self._on_change = on_change
        self._debounce_ms = debounce_ms
        self._example_dir = EXAMPLE_DIR if example_dir is None else Path(example_dir)
        self._lock = threading.Lock()
        self._current = RuleSet()
        self._hashes: dict[str, str] | None = None  # None until the first scan: it always notifies
        self._parsed: dict[str, tuple[str, Rule | LoadError]] = {}  # file -> (hash, result)

    @property
    def current(self) -> RuleSet:
        return self._current

    # --- startup -------------------------------------------------------------------------------------

    def start(self) -> None:
        """Delete stale temp files, seed an empty dir from ``rules.example/``, then load (always notifies)."""
        _assert_off_loop("start")
        with self._lock:
            self.rules_dir.mkdir(parents=True, exist_ok=True)
            for tmp in self.rules_dir.glob(".*.tmp"):
                with contextlib.suppress(OSError):
                    tmp.unlink()
            self._seed()
            self._hashes = None
            self._reload_locked()

    def _seed(self) -> None:
        if any(p.name not in RESERVED_FILES for p in self.rules_dir.glob("*.yml")):
            return
        if not self._example_dir.is_dir():
            return
        for src in sorted(self._example_dir.glob("*.yml")):
            if src.name in RESERVED_FILES:
                continue  # the side files seed themselves
            dest = self.rules_dir / src.name
            if not dest.exists():
                atomic_write(dest, src.read_bytes())
                log.info("seeded example rule %s", src.name)

    # --- reload --------------------------------------------------------------------------------------

    def reload(self) -> bool:
        """Full rescan; True if anything changed (then ``on_change`` was called)."""
        _assert_off_loop("reload")
        with self._lock:
            return self._reload_locked()

    def _parse_file(self, name: str, raw: bytes) -> Rule | LoadError:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return LoadError(name, "file is not valid UTF-8", None, raw.decode("utf-8", "replace"))
        try:
            rule = parse_rule(text, name, self._registry)
        except RuleError as exc:
            log.warning("invalid rule file=%s line=%s: %s", name, exc.line, exc.message)
            return LoadError(name, exc.message, exc.line, text)
        except Exception as exc:  # a plugin validator bug must not take the other rules down
            log.exception("rule file=%s could not be parsed", name)
            return LoadError(name, f"unexpected error: {exc}", None, text)
        return dataclasses.replace(rule, source_hash=_sha(raw))

    def _reload_locked(self) -> bool:
        raws: dict[str, bytes] = {}
        for path in sorted(self.rules_dir.glob("*.yml")):
            if path.name.startswith(".") or path.name in RESERVED_FILES or not path.is_file():
                continue
            try:
                raws[path.name] = path.read_bytes()
            except OSError:
                log.warning("cannot read rule file %s", path.name, exc_info=True)
        hashes = {name: _sha(raw) for name, raw in raws.items()}
        if hashes == self._hashes:
            return False
        parsed: dict[str, tuple[str, Rule | LoadError]] = {}
        for name, raw in raws.items():
            prev = self._parsed.get(name)
            parsed[name] = (
                prev if prev and prev[0] == hashes[name] else (hashes[name], self._parse_file(name, raw))
            )
        self._parsed = parsed
        self._hashes = hashes
        rules = sorted((r for _, r in parsed.values() if isinstance(r, Rule)), key=lambda r: r.id)
        errors = tuple(res for _, (_h, res) in sorted(parsed.items()) if isinstance(res, LoadError))
        sources = {r.id: raws[r.source_file].decode("utf-8") for r in rules}
        self._current = RuleSet(tuple(rules), errors, sources)
        try:
            self._on_change(self._current)
        except Exception:
            log.exception("on_change failed")
        return True

    # --- writes --------------------------------------------------------------------------------------

    def write_rule(self, rule_id: str, text: str) -> tuple[Rule, bool]:
        """Validate, atomically write exactly ``text``, reload. Returns (rule, created). Raises RuleError."""
        _assert_off_loop("write_rule")
        if not isinstance(rule_id, str) or RULE_ID_RE.fullmatch(rule_id) is None:
            raise RuleError("'id' must match ^[a-z0-9][a-z0-9-]{0,63}$", "id")
        filename = f"{rule_id}.yml"
        if filename in RESERVED_FILES:
            raise RuleError("'context' and 'commands' are reserved names", "id")
        rule = parse_rule(text, filename, self._registry)  # invalid text never reaches the disk
        with self._lock:
            path = self.rules_dir / filename
            created = not path.exists()
            atomic_write(path, text.encode("utf-8"))
            self._reload_locked()
            return dataclasses.replace(rule, source_hash=_sha(text.encode("utf-8"))), created

    def set_enabled(self, rule_id: str, enabled: bool) -> Rule:
        """Set or insert ``enabled:`` keeping comments and key order (ruamel round trip)."""
        _assert_off_loop("set_enabled")
        with self._lock:
            self._reload_locked()  # the watcher may not have seen a recent edit yet
            known = next((r for r in self._current.rules if r.id == rule_id), None)
            if known is None:
                raise RuleNotFound(f"unknown or invalid rule {rule_id!r}")
            path = self.rules_dir / known.source_file
            original = path.read_bytes().decode("utf-8")
            if known.enabled != enabled:
                y = _yaml(original)
                try:
                    doc = y.load(original)
                except YAMLError as exc:
                    raise RuleError(f"invalid YAML: {exc}") from None
                if "enabled" in doc:
                    doc["enabled"] = enabled
                else:
                    keys = list(doc)
                    after = keys.index("description") if "description" in keys else keys.index("id")
                    doc.insert(after + 1, "enabled", enabled)
                buf = io.StringIO()
                y.dump(doc, buf)
                text = buf.getvalue()
                if "\r\n" in original:
                    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
                parse_rule(text, known.source_file, self._registry)  # never write something invalid
                atomic_write(path, text.encode("utf-8"))
                self._reload_locked()
            return next(r for r in self._current.rules if r.id == rule_id)

    # --- watching ------------------------------------------------------------------------------------

    async def watch(self, stop_event: asyncio.Event | None = None) -> None:
        """Rescan on every change in the rules dir (debounced) until cancelled or ``stop_event`` is set."""
        import watchfiles

        def only_rule_files(_change, path: str) -> bool:
            name = os.path.basename(path)
            return name.endswith(".yml") and not name.startswith(".") and name not in RESERVED_FILES

        while stop_event is None or not stop_event.is_set():
            try:
                async for _changes in watchfiles.awatch(
                    self.rules_dir,
                    debounce=self._debounce_ms,
                    watch_filter=only_rule_files,
                    stop_event=stop_event,
                ):
                    try:
                        await asyncio.to_thread(self.reload)
                    except Exception:
                        log.exception("rules reload failed")
                return
            except Exception:
                log.exception("rules watcher failed; retrying in %ss", WATCH_RETRY_S)
                await asyncio.sleep(WATCH_RETRY_S)
