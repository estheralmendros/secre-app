"""``ChangeFeed``: coalesced "something changed" hints for the WebSocket (specs/mobile-app/prd.md S9).

Services call ``touch(topic, ...)`` after a commit, from any thread. The first touch after an idle period
schedules one flush ``window_s`` later; every topic touched until then is merged into a single
``{"type": "changed", "ts": ..., "topics": [...]}`` message for the authenticated sockets. Clients must treat
it as a hint to re-fetch, never as data."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import threading
from collections.abc import Callable, Mapping
from typing import Any

from app.notifier import WsHub
from app.timeutil import iso_utc

log = logging.getLogger(__name__)

TOPICS = ("inbox", "calendar", "rules", "runs", "context", "lists")

Touch = Callable[..., None]


def no_touch(*topics: str) -> None:
    """Default for services built without a feed (unit tests)."""


def touch_from(services: Mapping[str, Any], *topics: str) -> None:
    """Touch the feed registered as ``services["changes"]``; no-op when there is none."""
    feed = services.get("changes")
    if feed is not None:
        feed.touch(*topics)


class ChangeFeed:
    def __init__(self, hub: WsHub, clock: Callable[[], dt.datetime], window_s: float = 1.0):
        self._hub = hub
        self._clock = clock
        self.window_s = window_s
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        self._pending: set[str] = set()
        self._scheduled = False
        self._generation = 0  # bumped on (un)binding: callbacks of an older loop do nothing
        self._tasks: set[asyncio.Task] = set()

    def bind_loop(self, loop: asyncio.AbstractEventLoop | None) -> None:
        with self._lock:
            self._loop = loop
            self._generation += 1
            self._pending.clear()
            self._scheduled = False

    async def drain(self, timeout: float = 2.0) -> None:
        """Await the broadcasts already in flight (cancelling stragglers); call before ``bind_loop(None)``."""
        tasks = list(self._tasks)
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=timeout)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def touch(self, *topics: str) -> None:
        """Mark topics as changed. Any thread; unknown topic -> ValueError; no loop -> no-op."""
        unknown = [t for t in topics if t not in TOPICS]
        if unknown:
            raise ValueError(f"unknown change topic: {', '.join(unknown)}")
        with self._lock:
            loop = self._loop
            if loop is None or loop.is_closed():
                return
            self._pending.update(topics)
            if self._scheduled:
                return
            self._scheduled = True
            generation = self._generation
        try:
            loop.call_soon_threadsafe(self._arm, loop, generation)
        except RuntimeError:  # the loop closed in between
            with self._lock:
                if generation == self._generation:
                    self._pending.clear()
                    self._scheduled = False

    def _arm(self, loop: asyncio.AbstractEventLoop, generation: int) -> None:
        loop.call_later(self.window_s, self._flush, loop, generation)

    def _flush(self, loop: asyncio.AbstractEventLoop, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return
            topics = sorted(self._pending)
            self._pending.clear()
            self._scheduled = False
        if not topics:
            return
        message = {"type": "changed", "ts": iso_utc(self._clock()), "topics": topics}
        task = loop.create_task(self._send(message))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send(self, message: dict) -> None:
        try:
            await self._hub.broadcast(message)
        except Exception:
            log.exception("failed to broadcast a changed message")
