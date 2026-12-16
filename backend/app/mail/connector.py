"""One ``AccountWatcher`` per account: IDLE connection, catch-up sync, ingest, publish, health and alerts
(specs/email-triage/prd2.md sections 5 and 6)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
import ssl
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager as AsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from app import db
from app.bus import BusFull, Event, EventBus
from app.changes import Touch, no_touch
from app.mail import store
from app.mail.accounts import EmailAccount
from app.mail.classifier import classify
from app.mail.imap import ImapAuthError, ImapConnect, ImapError, ImapProtocolError, ImapSession
from app.mail.parse import parse_message
from app.notifier import Notifier
from app.timeutil import iso_utc

if TYPE_CHECKING:
    from app.mail.service import EmailTimings

log = logging.getLogger(__name__)

FOLDER = "INBOX"
CATCHUP_MAX = 200
MAX_ERROR_CHARS = 200
POISON_MAX_FAILURES = 3  # consecutive failures of one UID before it is skipped
STOP_TIMEOUT_S = 15.0

State = Literal["connecting", "connected", "error", "disabled"]


@dataclass
class AccountStatus:
    name: str
    provider: str
    user: str
    state: State
    last_error: str | None = None
    last_connected_at: datetime | None = None
    last_uid: int | None = None  # updated whenever email_sync_state is written
    last_ok_at: datetime | None = None  # internal: last successful server response
    disconnected_since: datetime | None = None  # internal, for the alert threshold


def short(exc: BaseException, password: str = "") -> str:
    """``str(exc)`` cut to 200 chars, the account password replaced by ``***`` (defense in depth)."""
    text = str(exc)
    if password:
        text = text.replace(password, "***")
    return text[:MAX_ERROR_CHARS]


def _minutes(seconds: float) -> int:
    return max(1, round(seconds / 60))


class AccountWatcher:
    def __init__(
        self,
        account: EmailAccount,
        status: AccountStatus,
        *,
        pool,
        db_slot: Callable[[], AsyncContextManager[None]],
        bus: EventBus,
        notifier: Notifier,
        clock: Callable[[], datetime],
        timings: EmailTimings,
        connect: ImapConnect,
        sleep: Callable[[float], Any] = asyncio.sleep,
        touch: Touch = no_touch,
    ):
        self._touch = touch
        self.account = account
        self.status = status
        self._pool = pool
        self._db_slot = db_slot
        self._bus = bus
        self._notifier = notifier
        self._clock = clock
        self._timings = timings
        self._connect = connect
        self._sleep = sleep
        self._task: asyncio.Task | None = None
        self._uidvalidity: int | None = None
        self._stop_timeout_s = STOP_TIMEOUT_S
        self._poison: tuple[int, int] = (0, 0)  # (uid, consecutive failures)
        # Outage bookkeeping (reset by a successful connect).
        self._outage_open = False
        self._disconnect_logged = False
        self._alert_sent = False

    # ---- lifecycle -------------------------------------------------------------------------------
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name=f"email-watcher-{self.account.name}")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            # Bounded: a task that swallowed the first cancellation is cancelled once more, then abandoned.
            for _attempt in (1, 2):
                task.cancel()
                await asyncio.wait({task}, timeout=self._stop_timeout_s)
                if task.done():
                    break
            else:
                log.warning("email watcher did not stop account=%s", self.account.name)
            if task.done() and not task.cancelled():
                task.exception()  # retrieve it: nobody else will
        self.status.state = "disabled"

    # ---- helpers ---------------------------------------------------------------------------------
    def _short(self, exc: BaseException) -> str:
        return short(exc, self.account.password)

    def _ok(self) -> None:
        self.status.last_ok_at = self._clock()

    async def _db(self, fn: Callable[..., Any], *args: Any) -> Any:
        def run() -> Any:
            with self._pool.connection() as conn:
                return fn(conn, *args)

        async with self._db_slot():
            return await asyncio.to_thread(run)

    def time_until_alert(self) -> float:
        """Seconds until the disconnected alert is due (infinity when one was already sent)."""
        since = self.status.disconnected_since
        if self._alert_sent or since is None:
            return float("inf")
        return (since - self._clock()).total_seconds() + self._timings.alert_after_s

    # ---- connection loop -------------------------------------------------------------------------
    async def _run(self) -> None:
        t = self._timings
        backoff = t.backoff_initial_s
        try:
            while True:
                self.status.state = "connecting"
                session: ImapSession | None = None
                try:
                    session = await self._connect(self.account)
                    await session.login(self.account.user, self.account.password)
                    self._ok()
                    if "IDLE" not in session.capabilities:
                        raise ImapError("server does not support IDLE")
                    info = await session.select(FOLDER)
                    self._ok()
                    self._uidvalidity = info.uidvalidity
                    await self._sync(session, info)
                    self._connected()
                    backoff = t.backoff_initial_s
                    while True:
                        self._ok()  # the IDLE start; a timed-out IDLE is not a sign of life
                        await session.idle(t.idle_refresh_s)
                        await self._sync(session, None)
                except ImapAuthError as exc:
                    await self._release(session)  # no half-open session during the long sleep
                    session = None
                    await self._failed(exc, auth=True)
                    await self._sleep(t.auth_retry_s)
                except (ImapError, OSError, TimeoutError, ssl.SSLError) as exc:
                    await self._release(session)
                    session = None
                    await self._failed(exc)
                    await self._sleep(min(backoff, max(0.0, self.time_until_alert())))
                    backoff = min(backoff * 2, t.backoff_max_s)
                except Exception as exc:
                    await self._release(session)
                    session = None
                    log.exception("email watcher error account=%s", self.account.name)
                    await self._failed(exc, unexpected=True)
                    await self._sleep(min(backoff, max(0.0, self.time_until_alert())))
                    backoff = min(backoff * 2, t.backoff_max_s)
                finally:
                    await self._release(session)
        finally:
            self.status.state = "disabled"

    @staticmethod
    async def _release(session: ImapSession | None) -> None:
        if session is not None:
            with contextlib.suppress(Exception):
                await session.logout()

    def _connected(self) -> None:
        st = self.status
        st.state = "connected"
        st.last_connected_at = self._clock()
        st.last_error = None
        st.disconnected_since = None
        if self._outage_open:
            log.info("email connected account=%s", self.account.name)
        self._outage_open = False
        self._disconnect_logged = False
        self._alert_sent = False

    async def _failed(self, exc: BaseException, *, auth: bool = False, unexpected: bool = False) -> None:
        st = self.status
        st.state = "error"
        if unexpected:
            st.last_error = f"unexpected error: {type(exc).__name__}"
        else:
            st.last_error = self._short(exc)
        if st.disconnected_since is None:
            st.disconnected_since = st.last_ok_at or self._clock()
        self._outage_open = True
        if not self._disconnect_logged:
            self._disconnect_logged = True
            log.warning(
                "email disconnected account=%s error=%s: %s",
                self.account.name,
                type(exc).__name__,
                self._short(exc),
            )
        name = self.account.name
        if auth:
            if not self._alert_sent:
                self._alert_sent = True
                await self._notifier.alert(
                    "Correo: error de acceso",
                    f"La cuenta «{name}» no puede iniciar sesión. Revisa la contraseña de aplicación "
                    "en /etc/assistant/email-accounts.yml y reinicia el servicio.",
                )
        elif self.time_until_alert() <= 0:
            self._alert_sent = True
            await self._notifier.alert(
                "Correo desconectado",
                f"La cuenta «{name}» lleva más de {_minutes(self._timings.alert_after_s)} min sin conexión. "
                f"Último error: {st.last_error}",
            )

    # ---- catch-up --------------------------------------------------------------------------------
    def _set_state(self, conn: sqlite3.Connection, uidvalidity: int, last_uid: int) -> None:
        with db.transaction(conn):
            store.set_sync_state(conn, self.account.name, FOLDER, uidvalidity, last_uid, self._clock())
        self.status.last_uid = last_uid

    async def _sync(self, session: ImapSession, info) -> None:
        name = self.account.name
        uidvalidity = info.uidvalidity if info is not None else self._uidvalidity
        assert uidvalidity is not None
        state = await self._db(store.get_sync_state, name, FOLDER)
        if state is None or state[0] != uidvalidity:
            if info is not None and info.uidnext:
                baseline = info.uidnext - 1
            else:
                baseline = await session.max_uid()
                self._ok()
            await self._db(self._set_state, uidvalidity, baseline)
            msg = "email baseline account=%s uidvalidity=%s last_uid=%s"
            changed = state is not None
            (log.warning if changed else log.info)(msg, name, uidvalidity, baseline)
            return
        last_uid = state[1]
        self.status.last_uid = last_uid
        found = await session.uid_search_from(last_uid + 1)
        self._ok()
        uids = sorted(u for u in found if u > last_uid)
        if len(uids) > CATCHUP_MAX:
            skipped, uids = uids[:-CATCHUP_MAX], uids[-CATCHUP_MAX:]
            await self._db(self._set_state, uidvalidity, max(skipped))
            log.warning("email catch-up skipped %d older messages account=%s", len(skipped), name)
        for uid in uids:
            try:
                await self._ingest(session, uidvalidity, uid)
            except Exception as exc:
                # Connection-level failures say nothing about this message; anything else repeating
                # on the same UID is a poison message that must not block the account for good.
                if isinstance(exc, ImapError) and not isinstance(exc, ImapProtocolError):
                    raise
                if isinstance(exc, OSError | TimeoutError):
                    raise
                failed_uid, count = self._poison
                count = count + 1 if failed_uid == uid else 1
                self._poison = (uid, count)
                if count < POISON_MAX_FAILURES:
                    raise
                await self._db(self._set_state, uidvalidity, uid)
                self._poison = (0, 0)
                log.error("email skipped account=%s uid=%d error=%s", name, uid, type(exc).__name__)
            else:
                self._poison = (0, 0)

    # ---- ingest ----------------------------------------------------------------------------------
    def _store(
        self, conn: sqlite3.Connection, uidvalidity: int, uid: int, msg, cls
    ) -> tuple[int | None, int | None]:
        name = self.account.name
        with db.transaction(conn):
            prior = store.find_by_message_id(conn, name, msg.message_id)
            email_id = store.insert_email(conn, name, uidvalidity, uid, msg, cls, self._clock(), prior)
            store.set_sync_state(conn, name, FOLDER, uidvalidity, uid, self._clock())
        if email_id is not None:
            self._touch("inbox")
        return email_id, prior

    async def _ingest(self, session: ImapSession, uidvalidity: int, uid: int) -> None:
        name = self.account.name
        raw = await session.fetch(uid)
        self._ok()
        if raw is None:  # expunged meanwhile
            await self._db(self._set_state, uidvalidity, uid)
            return
        msg = await asyncio.to_thread(parse_message, raw.header, raw.text, raw.internaldate or self._clock())
        lists = await self._db(store.load_triage_lists)

        def on_problem(pattern: str, problem: str) -> None:
            log.warning("email pattern skipped (%s): %s", problem, pattern)  # patterns are not secrets

        cls = await asyncio.to_thread(classify, msg, lists, on_problem)
        email_id, prior = await self._db(self._store, uidvalidity, uid, msg, cls)
        self.status.last_uid = uid
        if email_id is None:  # this UID was already ingested
            return
        if prior is not None:
            log.info("email re-ingested account=%s uid=%d duplicate_of=%d", name, uid, prior)
            return
        data = {
            "email_id": email_id,
            "account": name,
            "provider": self.account.provider,
            "uid": uid,
            "message_id": msg.message_id,
            "from_addr": msg.from_addr,
            "from_name": msg.from_name,
            "from_domain": msg.from_domain,
            "subject": msg.subject,
            "received_at": iso_utc(msg.received_at),
            "headers": dict(msg.headers),
            "excerpt": msg.excerpt,
            "level": cls.level,
            "reason": cls.reason,
        }
        await self._publish(Event("email.received", self._clock(), None, data), email_id)
        log.info("email ingested account=%s uid=%d level=%s reason=%s", name, uid, cls.level, cls.reason)

    async def _publish(self, event: Event, email_id: int) -> None:
        t = self._timings
        for attempt in range(t.publish_retry_max + 1):
            try:
                self._bus.publish(event)
                return
            except BusFull:
                if attempt < t.publish_retry_max:
                    await self._sleep(t.publish_retry_s)
        log.error("email.received dropped (bus full) email_id=%d", email_id)
