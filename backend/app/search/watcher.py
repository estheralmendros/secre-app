"""Filesystem watcher (specs/local-search/prd3.md section 4): events of the available folders -> callbacks.

The filter applies the scanner's rules (hidden, ignore globs, configured extension), so ignored files never
reach the service. The callbacks decide what an event means (``SearchService.on_change`` / ``on_delete``);
the night run still catches whatever the watcher misses.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from watchfiles import Change, awatch

from app.search.config import Folder, SearchConfig
from app.search.extract import kind_for
from app.search.scanner import _excluded

log = logging.getLogger(__name__)

DEBOUNCE_MS = 1600

Callback = Callable[[str, Path], Awaitable[None]]


class FolderWatcher:
    def __init__(self, config: SearchConfig, on_change: Callback, on_delete: Callback):
        self._config = config
        self._on_change = on_change
        self._on_delete = on_delete

    @staticmethod
    def _locate(roots: list[Folder], path: str) -> tuple[Folder, tuple[str, ...]] | None:
        for folder in roots:
            try:
                parts = Path(path).relative_to(folder.path).parts
            except ValueError:
                continue
            if parts:
                return folder, parts
        return None

    def _accepts(self, roots: list[Folder], path: str) -> bool:
        found = self._locate(roots, path)
        if found is None:
            return False
        folder, parts = found
        if _excluded(parts, folder.ignore):
            return False
        return kind_for(Path(path), self._config.extensions) is not None

    async def _call(self, callback: Callback, name: str, path: Path) -> None:
        try:
            await callback(name, path)
        except Exception:  # one bad event must not end the watcher
            log.warning("search watcher callback failed for %s", name, exc_info=True)

    async def run(self, roots: list[Folder], stop_event: asyncio.Event) -> None:
        if not roots:
            return
        roots = list(roots)
        try:
            async for changes in awatch(
                *(str(folder.path) for folder in roots),
                watch_filter=lambda _change, path: self._accepts(roots, path),
                stop_event=stop_event,
                debounce=DEBOUNCE_MS,
                recursive=True,
            ):
                await self._dispatch(roots, changes)
        except Exception as exc:
            log.warning("search watcher stopped: %s", type(exc).__name__)

    async def _dispatch(self, roots: list[Folder], changes) -> None:
        # One call per path and batch: a path that was added and modified (or replaced) exists now.
        alive: dict[str, bool] = {}
        for change, path in changes:
            alive[path] = alive.get(path, False) or change != Change.deleted
        for path in sorted(alive):
            found = self._locate(roots, path)
            if found is None or not self._accepts(roots, path):
                continue  # outside every root (should not happen) or ignored: belt and braces
            callback = self._on_change if alive[path] else self._on_delete
            await self._call(callback, found[0].name, Path(path))
