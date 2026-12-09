"""In-memory event bus: one queue, one sequential consumer (prd core-platform, section 2).

Events queued when the process stops are lost (documented decision: one user, low volume, no SD writes)."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import anyio.from_thread

from app.timeutil import iso_utc

log = logging.getLogger(__name__)

# At least one dot, so the internal type "schedule" cannot be posted from outside.
EVENT_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
EVENT_TYPE_MAX_LEN = 64


def is_valid_event_type(value: str) -> bool:
    return len(value) <= EVENT_TYPE_MAX_LEN and EVENT_TYPE_RE.fullmatch(value) is not None


@dataclass(frozen=True)
class Event:
    type: str  # e.g. "schedule", "context.wifi_connected"
    ts: datetime  # aware, UTC
    device_id: int | None  # None for server-side sources (scheduler, connectors)
    data: Mapping[str, Any]  # JSON-compatible

    def __post_init__(self) -> None:
        if self.ts.tzinfo is None or self.ts.utcoffset() is None:
            raise ValueError("Event.ts must be timezone-aware")

    def to_json(self) -> dict:
        return {
            "type": self.type,
            "ts": iso_utc(self.ts),
            "device_id": self.device_id,
            "data": dict(self.data),
        }


class BusFull(Exception):
    """The queue has no room: the caller should answer 503 BUS_FULL."""


Handler = Callable[[Event], Awaitable[None]]


class EventBus:
    def __init__(self, maxsize: int = 1000):
        self._queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=maxsize)
        self._handler: Handler | None = None
        self._default: Handler | None = None

    def publish(self, event: Event) -> None:
        """Queue an event without waiting. Event-loop thread only; raises BusFull when the queue is full."""
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            raise BusFull(f"event bus full (maxsize={self._queue.maxsize})") from None

    def publish_threadsafe(self, event: Event) -> None:
        """Publish from an AnyIO worker thread (sync endpoints). Runs ``publish`` on the event loop and waits
        for it, so BusFull is raised in the calling thread. Elsewhere it raises RuntimeError."""
        anyio.from_thread.run_sync(self.publish, event)

    def set_default_handler(self, handler: Handler | None) -> None:
        """The app's own consumer (the rule runner). It runs only while nothing was ``subscribe``d, so tests
        and later features can still take over the single consumer slot."""
        self._default = handler

    def subscribe(self, handler: Handler) -> None:
        if self._handler is not None:
            raise RuntimeError("the event bus supports exactly one consumer")
        self._handler = handler

    async def run(self) -> None:
        """Consume events one at a time, in publish order, until cancelled."""
        try:
            while True:
                event = await self._queue.get()
                try:
                    handler = self._handler or self._default
                    if handler is None:
                        log.info("event %s (no consumer subscribed)", event.type)
                    else:
                        await handler(event)
                except Exception:
                    log.exception("handler failed for event %s", event.type)
                finally:
                    self._queue.task_done()
        finally:
            self._rebuild_queue()

    def _rebuild_queue(self) -> None:
        """An asyncio.Queue binds to the first event loop that waits on it; a later lifespan runs on a new
        loop. Move the pending events to a fresh queue so the bus can be run again."""
        fresh: asyncio.Queue[Event] = asyncio.Queue(maxsize=self._queue.maxsize)
        while True:
            try:
                fresh.put_nowait(self._queue.get_nowait())
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                break
        self._queue = fresh
