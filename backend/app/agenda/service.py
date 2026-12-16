"""``CalendarService``: Google Calendar sync, status and failure alerts (specs/calendar/prd2.md section 5)."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as dt
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager as AsyncContextManager
from dataclasses import dataclass, field

import httpx

from app import db
from app.agenda import starting, store
from app.agenda.config import CalendarConfig
from app.agenda.google import CalendarAuthError, CalendarError, GoogleCalendarClient
from app.agenda.model import CalendarEvent, normalize, sync_window
from app.bus import EventBus
from app.changes import Touch, no_touch
from app.notifier import Notifier
from app.rules.loader import RuleSet
from app.timeutil import parse_iso

log = logging.getLogger(__name__)

CALENDAR_HTTP_TIMEOUT_S = 20.0
ALERT_AFTER_FAILURES = 2

AUTH_ALERT = (
    "Calendario: acceso denegado",
    "Google ha rechazado el acceso al calendario (token caducado o revocado). En el PC ejecuta "
    "«python -m app.cli calendar-auth --client-secret <archivo>.json», pega el bloque en "
    "/etc/assistant/calendar.yml y reinicia el servicio.",
)


@dataclass
class CalendarStatusEntry:
    calendar_id: str
    event_count: int | None = None  # rows in the window after the last success
    last_success_at: dt.datetime | None = None
    last_error: str | None = None  # None after a success


@dataclass
class CalendarStatus:
    enabled: bool
    sync_minutes: int | None
    last_sync_at: dt.datetime | None = None  # last finished attempt
    last_success_at: dt.datetime | None = None  # last attempt where every calendar succeeded
    last_error: str | None = None
    error_kind: str | None = None  # "auth" | "transient" | "api" | None
    consecutive_failures: int = 0
    calendars: list[CalendarStatusEntry] = field(default_factory=list)


class CalendarService:
    def __init__(
        self,
        config: CalendarConfig | None,
        *,
        pool: db.ConnectionPool,
        db_slot: Callable[[], AsyncContextManager[None]],
        bus: EventBus | None,
        notifier: Notifier | None,
        clock: Callable[[], dt.datetime],
        http: httpx.AsyncClient,
        touch: Touch = no_touch,
    ):
        self._touch = touch
        self.config = config
        self.enabled = config is not None
        self.lead_minutes: frozenset[int] = frozenset()
        self._pool = pool
        self._db_slot = db_slot
        self._bus = bus
        self._notifier = notifier
        self._clock = clock
        self._lock = asyncio.Lock()
        self._first_sync: asyncio.Task | None = None
        self._last_attempt: dt.datetime | None = None
        self._alerted = False
        self._client = GoogleCalendarClient(config, http, clock) if config is not None else None
        self._status = CalendarStatus(
            enabled=self.enabled,
            sync_minutes=config.sync_minutes if config is not None else None,
            calendars=[CalendarStatusEntry(c) for c in config.calendar_ids] if config is not None else [],
        )

    # --- lifecycle ---------------------------------------------------------------------------------

    async def start(self) -> None:
        """Load the persisted per-calendar state, then start the first sync without waiting for it."""
        if self.config is None:
            return
        async with self._db_slot():
            states = await asyncio.to_thread(self._load_states)
        for entry in self._status.calendars:
            if entry.calendar_id in states:
                ts, count = states[entry.calendar_id]
                entry.last_success_at, entry.event_count = parse_iso(ts), count
        times = [e.last_success_at for e in self._status.calendars if e.last_success_at is not None]
        if times and len(times) == len(self._status.calendars):
            self._status.last_success_at = min(times)
        self._first_sync = asyncio.create_task(self.sync())

    def _load_states(self) -> dict[str, tuple[str, int]]:
        with self._pool.connection() as conn:
            return store.sync_states(conn)

    async def stop(self) -> None:
        task, self._first_sync = self._first_sync, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    @property
    def pool(self) -> db.ConnectionPool:
        return self._pool

    @property
    def db_slot(self) -> Callable[[], AsyncContextManager[None]]:
        return self._db_slot

    @property
    def bus(self) -> EventBus | None:
        return self._bus

    def status(self) -> CalendarStatus:
        """A snapshot copy: ``_sync`` mutates the live state between awaits."""
        st = self._status
        return dataclasses.replace(st, calendars=[dataclasses.replace(c) for c in st.calendars])

    # --- sync --------------------------------------------------------------------------------------

    def sync_due(self, now: dt.datetime) -> bool:
        if self.config is None or self._lock.locked():
            return False
        if self._last_attempt is None:
            return True
        return now - self._last_attempt >= dt.timedelta(minutes=self.config.sync_minutes)

    async def sync(self) -> bool:
        """One attempt over every configured calendar. Never raises; True when all succeeded."""
        if self.config is None or self._lock.locked():
            return False
        async with self._lock:
            return await self._sync()

    async def _sync(self) -> bool:
        assert self.config is not None and self._client is not None
        now = self._clock()
        self._last_attempt = now
        window = sync_window(now)
        first_error: tuple[str, str] | None = None  # (kind, message)
        auth_error: tuple[str, str] | None = None
        total = 0
        entries = self._status.calendars
        for i, entry in enumerate(entries):
            try:
                items = await self._client.list_events(entry.calendar_id, *window)
                events = [e for item in items if (e := normalize(item, entry.calendar_id)) is not None]
                async with self._db_slot():
                    await asyncio.to_thread(self._write, entry.calendar_id, events, window, now)
            except CalendarError as exc:
                kind, message = exc.kind, str(exc)
                log.warning(
                    "calendar sync failed calendar=%s kind=%s error=%s", entry.calendar_id, kind, message
                )
            except Exception as exc:
                kind, message = "api", f"unexpected: {type(exc).__name__}"
                log.exception("calendar sync failed calendar=%s kind=api (unexpected)", entry.calendar_id)
            else:
                entry.event_count, entry.last_success_at, entry.last_error = len(events), now, None
                total += len(events)
                continue
            entry.last_error = message
            first_error = first_error or (kind, message)
            if kind == CalendarAuthError.kind:
                auth_error = auth_error or (kind, message)
                for rest in entries[i + 1 :]:  # same token: no point in asking again
                    rest.last_error = message
                break
        ok = first_error is None
        if ok:
            log.info("calendar sync ok calendars=%d events=%d", len(entries), total)
        await self._finish(now, ok, auth_error or first_error)
        return ok

    def _write(
        self,
        calendar_id: str,
        events: list[CalendarEvent],
        window: tuple[dt.datetime, dt.datetime],
        now: dt.datetime,
    ) -> None:
        with self._pool.connection() as conn:
            before = conn.total_changes
            with db.transaction(conn):
                store.replace_window(conn, calendar_id, events, window[0], window[1], now)
            if conn.total_changes != before:
                self._touch("calendar")

    async def _finish(self, now: dt.datetime, ok: bool, error: tuple[str, str] | None) -> None:
        st = self._status
        st.last_sync_at = now
        if ok:
            st.last_success_at, st.last_error, st.error_kind, st.consecutive_failures = now, None, None, 0
            if self._alerted:
                self._alerted = False
                await self._recovered()
            return
        assert error is not None
        st.error_kind, st.last_error = error
        st.consecutive_failures += 1
        if st.consecutive_failures == ALERT_AFTER_FAILURES and not self._alerted and self._notifier:
            self._alerted = True
            await self._notifier.alert(*self._alert_text(error))

    def _alert_text(self, error: tuple[str, str]) -> tuple[str, str]:
        kind, message = error
        if kind == "auth":
            return AUTH_ALERT
        assert self.config is not None
        return (
            "Calendario: error de sincronización",
            f"Han fallado {ALERT_AFTER_FAILURES} sincronizaciones seguidas con Google Calendar. "
            f"Último error: {message}. Se reintentará cada {self.config.sync_minutes} min.",
        )

    async def _recovered(self) -> None:
        if self._notifier is None:
            return
        try:
            await self._notifier.notify(
                "Calendario: sincronización restablecida",
                "La sincronización con Google Calendar vuelve a funcionar.",
                priority="low",
                tags=["white_check_mark"],
                rule=None,
            )
        except Exception as exc:
            log.error("could not send calendar recovery notice: %s", exc)

    # --- hooks -------------------------------------------------------------------------------------

    async def on_ruleset(self, ruleset: RuleSet) -> None:
        self.lead_minutes = frozenset(
            r.when.params["minutes_before"]
            for r in ruleset.rules
            if r.enabled and r.when.name == "calendar.event_starting"
        )

    async def tick(self, now: dt.datetime) -> None:
        """The ``calendar:tick`` job body: the optional sync, then the event-start check (prd3 section 3)."""
        if self.sync_due(now):
            await self.sync()
            now = self._clock()  # a slow sync must not make a started meeting look upcoming
        await starting.publish_due(self, now)
