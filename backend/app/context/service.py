"""ContextService: in-memory cache over ``context_state`` with write-through, ``context.changed`` events
and the notification mode policy (specs/phone-signals/prd.md section 4.4).

Reads (``snapshot``, ``policy``) are lock-free: they read one attribute holding an immutable mapping.
Writes (``apply_sync``, ``load``) run in worker threads under a ``threading.Lock``.

The async helpers (``apply_event``, ``set_mode``, ``clear_override``) publish ``context.changed`` themselves
(on the loop thread); sync callers pass their changes to ``publish_changes(threadsafe=True)``."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal

from app import db
from app.bus import BusFull, Event, EventBus
from app.context import state, store
from app.context.config import ContextConfig
from app.context.state import ContextChange, ContextSnapshot, StateRow, Write
from app.db import ConnectionPool
from app.rules.sidefile import SideFile

log = logging.getLogger(__name__)

Source = Literal["auto", "manual"]


@dataclass(frozen=True)
class ModePolicy:
    mode: str
    min_priority: str


@dataclass(frozen=True)
class ModeResult:
    snapshot: ContextSnapshot
    changes: tuple[ContextChange, ...]
    until: dt.datetime | None
    capped: bool


def _freeze(rows: Mapping[str, StateRow]) -> Mapping[str, StateRow]:
    return MappingProxyType(dict(rows))


class ContextService:
    def __init__(
        self,
        pool: Callable[[], ConnectionPool],
        config: SideFile[ContextConfig],
        bus: EventBus,
        clock: Callable[[], dt.datetime],
    ):
        self._pool = pool
        self._config = config
        self._bus = bus
        self._clock = clock
        self._rows: Mapping[str, StateRow] = _freeze({})
        self._write_lock = threading.Lock()
        self._warned: tuple[int, set[str]] = (0, set())

    # --- reads: no I/O, no lock ------------------------------------------------------------------

    @property
    def config(self) -> ContextConfig:
        return self._config.current

    def snapshot(self, now: dt.datetime) -> ContextSnapshot:
        config = self._config.current
        snap = state.effective(self._rows, config, now)
        self._warn_unknown_mode(config, snap.mode.value)
        return snap

    def policy(self, now: dt.datetime) -> ModePolicy | None:
        mode = self.snapshot(now).mode
        return None if mode.value is None else ModePolicy(mode.value, mode.min_priority)

    def _warn_unknown_mode(self, config: ContextConfig, mode: str | None) -> None:
        """One warning per config load and unknown mode id (the config object is replaced on each load)."""
        if mode is None or mode in config.modes:
            return
        marker, seen = self._warned
        if marker != id(config):
            seen = set()
            self._warned = (id(config), seen)
        if mode not in seen:
            seen.add(mode)
            log.warning("context mode %r is not in context.yml; it suppresses nothing", mode)

    # --- writes: worker threads only ---------------------------------------------------------------

    def load(self, conn=None) -> None:
        """Rows -> cache. Startup passes a dedicated connection (it must not wait for a free pooled one)."""
        with self._write_lock:
            if conn is not None:
                self._rows = _freeze(store.load_rows(conn))
                return
            with self._pool().connection() as pooled:
                self._rows = _freeze(store.load_rows(pooled))

    def apply_sync(
        self,
        conn,
        plan: Callable[[Mapping[str, StateRow]], list[Write]],
        now: dt.datetime,
        *,
        device_id: int | None,
        origin: str,
        source: Source,
    ) -> list[ContextChange]:
        """``source`` is not used here: it travels with the returned changes to ``publish_changes``."""
        config = self._config.current
        with self._write_lock:
            rows = self._rows
            before = state.effective(rows, config, now)
            writes = plan(rows)
            if not writes:
                return []
            with db.transaction(conn):
                for w in writes:
                    if w.delete:
                        store.delete_row(conn, w.key)
                    else:
                        store.upsert_row(conn, StateRow(w.key, w.value, now, w.expires_at, device_id, origin))
            fresh = _freeze(store.load_rows(conn))
            self._rows = fresh
            return state.diff(before, state.effective(fresh, config, now))

    def publish_changes(self, changes, source: Source, origin: str, *, threadsafe: bool) -> None:
        publish = self._bus.publish_threadsafe if threadsafe else self._bus.publish
        for c in changes:
            data: dict[str, Any] = {
                "key": c.key,
                "old": c.old,
                "new": c.new,
                "source": source,
                "origin": origin,
            }
            try:
                publish(Event("context.changed", self._clock(), None, data))
            except BusFull:
                log.warning("event bus full: context.changed for %s dropped (state change stands)", c.key)

    # --- async helpers (event loop) ----------------------------------------------------------------

    async def _apply(self, plan, now, *, device_id, origin, source: Source, db_slot) -> list[ContextChange]:
        async with db_slot():
            with self._pool().connection() as conn:
                changes = await asyncio.to_thread(
                    self.apply_sync, conn, plan, now, device_id=device_id, origin=origin, source=source
                )
        self.publish_changes(changes, source, origin, threadsafe=False)
        return changes

    async def apply_event(self, event: Event, db_slot) -> list[ContextChange]:
        now = self._clock()
        config = self._config.current
        return await self._apply(
            lambda rows: state.plan_event(event, rows, config, now),
            now,
            device_id=event.device_id,
            origin=f"event:{event.type}",
            source="auto",
            db_slot=db_slot,
        )

    async def set_mode(
        self,
        mode: str,
        *,
        manual: bool,
        until: dt.datetime | None,
        origin: str,
        device_id: int | None,
        db_slot,
    ) -> ModeResult:
        now = self._clock()
        config = self._config.current
        result: dict[str, Any] = {"until": None, "capped": False}

        def plan(rows):
            if not manual:
                return state.plan_auto_mode(mode, config, rows, now)
            writes, result["until"], result["capped"] = state.plan_manual_mode(mode, until, config, now)
            return writes

        changes = await self._apply(
            plan,
            now,
            device_id=device_id,
            origin=origin,
            source="manual" if manual else "auto",
            db_slot=db_slot,
        )
        return ModeResult(self.snapshot(now), tuple(changes), result["until"], result["capped"])

    async def clear_override(self, *, origin: str, device_id: int | None, db_slot) -> ModeResult:
        now = self._clock()
        changes = await self._apply(
            lambda rows: state.plan_clear_override(rows, now),
            now,
            device_id=device_id,
            origin=origin,
            source="manual",
            db_slot=db_slot,
        )
        return ModeResult(self.snapshot(now), tuple(changes), None, False)
