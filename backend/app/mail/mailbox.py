"""Command client for the email actions: label, move, archive (specs/email-triage/prd2.md section 7).

One lazy IMAP session per account, serialised by a lock and closed after a quiet period. Never STOREs
flags, never EXPUNGEs, never COPYs."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeVar

from app.mail.accounts import DEFAULT_ARCHIVE_FOLDER, EmailAccount
from app.mail.connector import short
from app.mail.imap import (
    ImapAuthError,
    ImapConnect,
    ImapError,
    ImapNoSuchFolder,
    ImapProtocolError,
    ImapSession,
)

if TYPE_CHECKING:
    from app.mail.service import EmailTimings

MAILBOX_CONNECT_TIMEOUT_S = 10.0
MAILBOX_COMMAND_TIMEOUT_S = 10.0
FOLDER = "INBOX"

T = TypeVar("T")


class MailboxError(Exception):
    """``str()`` is the English action error, e.g. "message is no longer in INBOX"."""


@dataclass(frozen=True)
class EmailRef:
    uidvalidity: int
    uid: int


class MailboxClient:
    def __init__(self, account: EmailAccount, connect: ImapConnect, timings: EmailTimings):
        self.account = account
        self._connect = connect
        self._timings = timings
        self._lock = asyncio.Lock()
        self._session: ImapSession | None = None
        self._uidvalidity: int | None = None
        self._deadline = 0.0
        self._closed = False
        self._timer: asyncio.Task | None = None
        self._background: set[asyncio.Task] = set()

    # ---- public commands -------------------------------------------------------------------------
    async def add_label(self, email: EmailRef, label: str) -> None:
        if self.account.provider != "gmail":
            raise MailboxError("labels need a gmail account; use email.move")

        async def op(session: ImapSession) -> None:
            await session.store_gmail_labels(email.uid, add=[label])

        await self._command(email, op)

    async def move(self, email: EmailRef, folder: str) -> None:
        async def op(session: ImapSession) -> None:
            await self._do_move(session, email, folder)

        await self._command(email, op)

    async def archive(self, email: EmailRef) -> str | None:
        if self.account.provider == "gmail":

            async def gmail_op(session: ImapSession) -> None:
                await session.store_gmail_labels(email.uid, remove=["\\Inbox"])

            await self._command(email, gmail_op)
            return None
        folder = self.account.archive_folder or DEFAULT_ARCHIVE_FOLDER
        await self.move(email, folder)
        return folder

    async def close(self) -> None:
        self._closed = True  # a later command must not open a session nothing would close
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await timer
        async with self._lock:
            session, self._session, self._uidvalidity = self._session, None, None
            if session is not None:
                await self._logout(session)
        if self._background:
            await asyncio.gather(*self._background, return_exceptions=True)

    # ---- internals -------------------------------------------------------------------------------
    @staticmethod
    async def _logout(session: ImapSession) -> None:
        with contextlib.suppress(Exception):
            await session.logout()

    def _drop(self, session: ImapSession | None = None) -> None:
        """Forget the session now and log it out in the background (never delays a cancellation)."""
        if session is None:
            session, self._session, self._uidvalidity = self._session, None, None
        elif session is self._session:
            self._session, self._uidvalidity = None, None
        if session is None:
            return
        task = asyncio.get_running_loop().create_task(self._logout(session))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _open(self) -> ImapSession:
        session = await self._connect(
            self.account,
            connect_timeout_s=MAILBOX_CONNECT_TIMEOUT_S,
            command_timeout_s=MAILBOX_COMMAND_TIMEOUT_S,
        )
        try:
            await session.login(self.account.user, self.account.password)
            info = await session.select(FOLDER)
        except BaseException:
            self._drop(session)
            raise
        self._session, self._uidvalidity = session, info.uidvalidity
        return session

    def _touch(self) -> None:
        loop = asyncio.get_running_loop()
        self._deadline = loop.time() + self._timings.mailbox_idle_close_s
        if self._timer is None or self._timer.done():
            self._timer = loop.create_task(self._idle_close())

    async def _idle_close(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            delay = self._deadline - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
                continue
            async with self._lock:  # never logs out in the middle of a command
                if loop.time() < self._deadline:
                    continue
                session, self._session, self._uidvalidity = self._session, None, None
                self._timer = None
                if session is not None:
                    await self._logout(session)
                return

    async def _command(self, email: EmailRef, op: Callable[[ImapSession], Awaitable[T]]) -> T:
        async with self._lock:
            if self._closed:
                raise MailboxError("mailbox client closed")
            for attempt in (1, 2):
                reused = self._session is not None
                try:
                    session = self._session or await self._open()
                    if self._uidvalidity != email.uidvalidity:
                        if reused and attempt == 1:  # the session may predate a real UIDVALIDITY change
                            self._drop()
                            continue
                        raise MailboxError("mailbox UIDVALIDITY changed")
                    if not await session.uid_exists(email.uid):
                        raise MailboxError("message is no longer in INBOX")
                    result = await op(session)
                    self._touch()
                    return result
                except MailboxError:
                    self._touch()
                    raise
                except ImapAuthError:
                    self._drop()
                    raise MailboxError("login failed") from None
                except ImapProtocolError as exc:  # the server answered NO/BAD: the session is healthy
                    self._touch()
                    raise MailboxError(f"imap error: {short(exc, self.account.password)}") from None
                except (ImapError, OSError) as exc:  # timeouts, lost link, ...: reconnect once
                    self._drop()
                    if reused and attempt == 1:
                        continue
                    raise MailboxError(f"imap error: {short(exc, self.account.password)}") from None
                except BaseException:  # cancellation, or anything unexpected in the middle of a command
                    self._drop()
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

    async def _do_move(self, session: ImapSession, email: EmailRef, folder: str) -> None:
        if "MOVE" not in session.capabilities:
            raise MailboxError("server does not support MOVE (RFC 6851)")
        attrs = await session.folder_attributes(folder)
        if attrs is None:
            raise MailboxError(f"folder does not exist: {folder}")
        if "\\trash" in attrs or "\\junk" in attrs:
            raise MailboxError(f"destination is a trash or spam folder: {folder}")
        try:
            await session.move(email.uid, folder)
        except ImapNoSuchFolder:
            raise MailboxError(f"folder does not exist: {folder}") from None
