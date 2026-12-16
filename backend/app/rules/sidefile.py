"""One YAML side file in the rules dir (``context.yml``, ``commands.yml``): seeded, live-reloaded,
keep-last-valid (specs/phone-signals/prd.md section 1.2).

Thread affinity as in ``loader.RuleStore``: ``start``/``reload`` do blocking file I/O and raise
``RuntimeError`` on the event loop thread; ``on_change`` hooks run in the calling thread."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, TypeVar

from app.rules.loader import DEBOUNCE_MS, WATCH_RETRY_S, atomic_write

log = logging.getLogger(__name__)

T = TypeVar("T")


class SideFileError(Exception):
    """Raised by a parse function: ``args[0]`` is the message, ``line`` the 1-based line when known."""

    def __init__(self, message: str, line: int | None = None):
        super().__init__(message)
        self.line = line


@dataclass(frozen=True)
class SideFileStatus:
    file: str
    present: bool
    error: str | None
    line: int | None
    loaded_at: dt.datetime | None


def _assert_off_loop(what: str) -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError(f"SideFile.{what} does blocking I/O and must not be called on the event loop thread")


_MISSING = object()


class SideFile(Generic[T]):
    def __init__(
        self,
        path: Path,
        parse: Callable[[str], T],
        empty: T,
        *,
        example: Path | None,
        debounce_ms: int = DEBOUNCE_MS,
        clock: Callable[[], dt.datetime],
    ):
        self.path = Path(path)
        self._parse = parse
        self._empty = empty
        self._example = None if example is None else Path(example)
        self._debounce_ms = debounce_ms
        self._clock = clock
        self._value: T = empty
        self._status = SideFileStatus(self.path.name, False, None, None, None)
        self._raw: object = _MISSING  # bytes last seen, or None for "absent"; _MISSING before the first load
        self.on_change: list[Callable[[T], None]] = []

    @property
    def current(self) -> T:
        return self._value

    @property
    def status(self) -> SideFileStatus:
        return self._status

    def start(self) -> None:
        _assert_off_loop("start")
        if not self.path.exists() and self._example is not None and self._example.is_file():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, self._example.read_bytes())
            log.info("seeded %s", self.path.name)
        self._raw = _MISSING
        self.reload()

    def reload(self) -> bool:
        _assert_off_loop("reload")
        try:
            raw: bytes | None = self.path.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError:
            log.warning("cannot read %s", self.path.name, exc_info=True)
            self._status = SideFileStatus(
                self.path.name, True, "cannot read file", None, self._status.loaded_at
            )
            return False
        if raw == self._raw:
            return False
        self._raw = raw
        if raw is None:
            self._status = SideFileStatus(self.path.name, False, None, None, self._clock())
            return self._apply(self._empty)
        error: tuple[str, int | None] | None = None
        try:
            value = self._parse(raw.decode("utf-8"))
        except UnicodeDecodeError:
            error = ("file is not valid UTF-8", None)
        except SideFileError as exc:
            error = (exc.args[0], exc.line)
        except Exception as exc:
            log.exception("%s could not be parsed", self.path.name)
            error = (f"unexpected error: {exc}", None)
        if error is not None:
            log.warning("invalid %s line=%s: %s", self.path.name, error[1], error[0])
            self._status = SideFileStatus(self.path.name, True, error[0], error[1], self._status.loaded_at)
            return False
        self._status = SideFileStatus(self.path.name, True, None, None, self._clock())
        return self._apply(value)

    def _apply(self, value: T) -> bool:
        changed = value != self._value
        self._value = value
        # Hooks run on every successful load (start included); a failing hook never breaks the load.
        for hook in list(self.on_change):
            try:
                hook(value)
            except Exception:
                log.exception("%s on_change hook failed", self.path.name)
        return changed

    async def watch(self, stop_event: asyncio.Event | None = None) -> None:
        import watchfiles

        name = self.path.name

        def only_own_file(_change, path: str) -> bool:
            return os.path.basename(path) == name

        while stop_event is None or not stop_event.is_set():
            try:
                async for _changes in watchfiles.awatch(
                    self.path.parent,
                    debounce=self._debounce_ms,
                    watch_filter=only_own_file,
                    stop_event=stop_event,
                ):
                    try:
                        await asyncio.to_thread(self.reload)
                    except Exception:
                        log.exception("%s reload failed", name)
                return
            except Exception:
                log.exception("%s watcher failed; retrying in %ss", name, WATCH_RETRY_S)
                await asyncio.sleep(WATCH_RETRY_S)
