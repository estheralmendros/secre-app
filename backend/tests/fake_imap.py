"""In-memory IMAP seam for the connector, mailbox and service tests (specs/email-triage/prd2.md section 9).

``FakeImapServer`` holds one account's mailbox plus scripted failures; ``fake_connect(server)`` returns an
``ImapConnect`` that opens ``FakeImapSession`` objects (an ``ImapSession`` implementation). Every call is
recorded in ``server.calls`` as ``(command, *args)``; the password is never recorded.

Scripted failures: ``auth_error``, ``connect_error``, ``drop_on_command(n)``, ``drop_sessions()``,
``no_idle()``, ``no_move()``, ``hang()`` (the live sessions go silent: no data and no error until the
timeout the session was connected with), ``hang_command(name)`` / ``block(name)`` for one command,
``fail_next(name, exc)`` (the next ``name`` command raises ``exc``) and ``fetch_errors[uid] = exc`` (every
fetch of that UID raises).
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass, field

from app.mail.accounts import EmailAccount
from app.mail.imap import (
    ImapAuthError,
    ImapConnect,
    ImapError,
    ImapNoSuchFolder,
    RawMessage,
    SelectInfo,
)

DEFAULT_PASSWORD = "s3cret-pw"
INTERNALDATE = dt.datetime(2026, 12, 9, 6, 0, tzinfo=dt.UTC)
GMAIL_ALL_MAIL = "[Gmail]/All Mail"


def make_account(
    name: str = "personal",
    provider: str = "gmail",
    password: str = DEFAULT_PASSWORD,
    archive_folder: str | None = None,
) -> EmailAccount:
    return EmailAccount(
        name=name,
        provider=provider,  # type: ignore[arg-type]
        host="imap.example.com",
        user=f"{name}@example.com",
        password=password,
        archive_folder=archive_folder,
    )


def make_message(
    *,
    message_id: str | None = "<m1@example.com>",
    from_addr: str = "ana@example.com",
    from_name: str = "Ana",
    subject: str = "Hola",
    body: str = "Hola, ¿qué tal?",
) -> tuple[bytes, bytes]:
    lines = [f"From: {from_name} <{from_addr}>", "To: yo@example.com", f"Subject: {subject}"]
    if message_id is not None:
        lines.append(f"Message-ID: {message_id}")
    lines += ["MIME-Version: 1.0", 'Content-Type: text/plain; charset="utf-8"', "", ""]
    return "\r\n".join(lines).encode(), body.encode()


@dataclass
class FakeMessage:
    uid: int
    internaldate: dt.datetime | None
    header: bytes
    text: bytes
    labels: set[str] = field(default_factory=set)
    flags: set[str] = field(default_factory=set)


class FakeImapServer:
    def __init__(self, *, password: str | None = None):
        self.uidvalidity = 1
        self.report_uidnext = True
        self.capabilities: set[str] = {"IMAP4REV1", "IDLE", "MOVE", "UIDPLUS"}
        self.folders: dict[str, dict[int, FakeMessage]] = {"INBOX": {}}
        self.folder_attrs: dict[str, frozenset[str]] = {}
        self.password = password  # when set, LOGIN with another password is rejected
        self.calls: list[tuple] = []
        self.connects: list[dict] = []
        self.sessions: list[FakeImapSession] = []
        self.auth_error = False
        self.echo_password = False  # the auth error text includes the password (a hostile server)
        self.connect_error: BaseException | None = None
        self._next_uid = 1
        self._drop_in: int | None = None
        self._hang_cmds: list[str] = []
        self._blocks: dict[str, asyncio.Event] = {}
        self._fail_next: dict[str, BaseException] = {}
        self.fetch_errors: dict[int, BaseException] = {}

    # ---- scripting -------------------------------------------------------------------------------
    @property
    def inbox(self) -> dict[int, FakeMessage]:
        return self.folders["INBOX"]

    def add_folder(self, name: str, *attrs: str) -> None:
        self.folders.setdefault(name, {})
        self.folder_attrs[name] = frozenset(a.lower() for a in attrs)

    def add_message(
        self, header: bytes | None = None, text: bytes | None = None, *, folder: str = "INBOX", **kw
    ) -> int:
        if header is None:
            header, text = make_message(**kw)
        uid = self._next_uid
        self._next_uid += 1
        labels = {"\\Inbox"} if folder == "INBOX" else set()
        self.folders[folder][uid] = FakeMessage(uid, INTERNALDATE, header, text or b"", labels)
        return uid

    def deliver(self, header: bytes | None = None, text: bytes | None = None, **kw) -> int:
        """A new INBOX message; wakes every IDLE that is waiting."""
        uid = self.add_message(header, text, **kw)
        for s in self.sessions:
            s._wake()
        return uid

    def return_to_inbox(self, folder: str, uid: int) -> int:
        """Move a message back into INBOX under a NEW uid (same headers, so the same Message-ID)."""
        old = self.folders[folder].pop(uid)
        return self.deliver(old.header, old.text)

    @property
    def uidnext(self) -> int:
        return self._next_uid

    def drop_on_command(self, n: int) -> None:
        """The n-th next command (1 = the very next one, any session) fails and kills its session."""
        self._drop_in = n

    def drop_sessions(self) -> None:
        """The link dies: every open session errors (an IDLE in progress raises)."""
        for s in self.sessions:
            s.dead = True
            s._wake(force=True)

    def no_idle(self) -> None:
        self.capabilities.discard("IDLE")

    def no_move(self) -> None:
        self.capabilities.discard("MOVE")

    def hang(self) -> None:
        """Every open session goes silent: IDLE keeps waiting without a push, every later command hangs
        (no data, no error) until the session's command timeout."""
        for s in self.sessions:
            s.hung = True

    def hang_command(self, name: str) -> None:
        """The next command called ``name`` (any session) hangs until that session's command timeout."""
        self._hang_cmds.append(name)

    def fail_next(self, name: str, exc: BaseException) -> None:
        """The next command called ``name`` (any session) raises ``exc``; the session stays usable."""
        self._fail_next[name] = exc

    def block(self, name: str) -> asyncio.Event:
        """The next command called ``name`` waits until the returned event is set."""
        ev = asyncio.Event()
        self._blocks[name] = ev
        return ev

    # ---- inspection ------------------------------------------------------------------------------
    def calls_named(self, name: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == name]

    @property
    def open_sessions(self) -> list[FakeImapSession]:
        return [s for s in self.sessions if not s.closed]

    def all_flags(self) -> set[str]:
        return {f for folder in self.folders.values() for m in folder.values() for f in m.flags}


class FakeImapSession:
    def __init__(self, server: FakeImapServer, connect_timeout_s: float, command_timeout_s: float):
        self.server = server
        self.connect_timeout_s = connect_timeout_s
        self.command_timeout_s = command_timeout_s
        self.capabilities: frozenset[str] = frozenset()
        self.closed = False
        self.dead = False
        self.hung = False
        self.selected: str | None = None
        self._push = asyncio.Event()

    def _wake(self, force: bool = False) -> None:
        if force or (not self.closed and not self.hung and self.selected == "INBOX"):
            self._push.set()

    async def _hang(self, name: str) -> None:
        await asyncio.sleep(self.command_timeout_s)
        raise ImapError(f"timeout: {name}")

    async def _cmd(self, name: str, *args) -> None:
        srv = self.server
        srv.calls.append((name, *args))
        if self.closed:
            raise ImapError("connection closed")
        await asyncio.sleep(0)
        if self.dead:
            raise ImapError("connection lost")
        if srv._drop_in is not None:
            srv._drop_in -= 1
            if srv._drop_in <= 0:
                srv._drop_in = None
                self.dead = True
                raise ImapError("connection lost")
        failure = srv._fail_next.pop(name, None)
        if failure is not None:
            raise failure
        gate = srv._blocks.pop(name, None)
        if gate is not None:
            await gate.wait()
        if self.hung:
            await self._hang(name)
        if name in srv._hang_cmds:
            srv._hang_cmds.remove(name)
            await self._hang(name)

    async def login(self, user: str, password: str) -> None:
        await self._cmd("login", user)
        srv = self.server
        if srv.auth_error or (srv.password is not None and password != srv.password):
            text = "LOGIN rejected"
            if srv.echo_password:
                text += f" for password {password}"
            raise ImapAuthError(text)
        self.capabilities = frozenset(srv.capabilities)

    async def select(self, folder: str) -> SelectInfo:
        await self._cmd("select", folder)
        if folder not in self.server.folders:
            raise ImapNoSuchFolder("no such folder")
        self.selected = folder
        return SelectInfo(
            self.server.uidvalidity, self.server.uidnext if self.server.report_uidnext else None
        )

    def _inbox(self) -> dict[int, FakeMessage]:
        return self.server.folders[self.selected or "INBOX"]

    async def uid_search_from(self, first_uid: int) -> list[int]:
        await self._cmd("uid_search_from", first_uid)
        return sorted(u for u in self._inbox() if u >= first_uid)

    async def max_uid(self) -> int:
        await self._cmd("max_uid")
        return max(self._inbox(), default=0)

    async def fetch(self, uid: int) -> RawMessage | None:
        await self._cmd("fetch", uid)  # BODY.PEEK semantics: never touches flags
        if uid in self.server.fetch_errors:
            raise self.server.fetch_errors[uid]
        m = self._inbox().get(uid)
        return None if m is None else RawMessage(uid, m.internaldate, m.header, m.text)

    async def uid_exists(self, uid: int) -> bool:
        await self._cmd("uid_exists", uid)
        return uid in self._inbox()

    async def idle(self, timeout_s: float) -> bool:
        await self._cmd("idle", timeout_s)
        if self._push.is_set():
            self._push.clear()
            if self.dead:
                raise ImapError("connection lost during IDLE")
            return True
        try:
            await asyncio.wait_for(self._push.wait(), timeout_s)
        except TimeoutError:
            return False
        self._push.clear()
        if self.dead:
            raise ImapError("connection lost during IDLE")
        return True

    async def store_gmail_labels(self, uid: int, *, add=(), remove=()) -> None:
        await self._cmd("store_gmail_labels", uid, tuple(add), tuple(remove))
        m = self._inbox().get(uid)
        if m is None:
            return
        m.labels |= set(add)
        m.labels -= set(remove)
        if "\\Inbox" in remove:  # Gmail: the message leaves INBOX, it is not deleted
            del self._inbox()[uid]
            self.server.folders.setdefault(GMAIL_ALL_MAIL, {})[uid] = m

    async def move(self, uid: int, folder: str) -> None:
        await self._cmd("move", uid, folder)
        if folder not in self.server.folders:
            raise ImapNoSuchFolder("[TRYCREATE] no such folder")
        m = self._inbox().pop(uid, None)
        if m is not None:
            self.server.folders[folder][uid] = m

    async def folder_attributes(self, folder: str) -> frozenset[str] | None:
        await self._cmd("folder_attributes", folder)
        if folder not in self.server.folders:
            return None
        return self.server.folder_attrs.get(folder, frozenset())

    async def logout(self) -> None:
        self.server.calls.append(("logout",))
        self.closed = True


def fake_connect(
    server: FakeImapServer, *, connect_timeout_s: float = 30.0, command_timeout_s: float = 60.0
) -> ImapConnect:
    """An ``ImapConnect``; ``connect_timeout_s`` / ``command_timeout_s`` are the defaults when the caller
    passes none (the mailbox client passes its own, recorded in ``server.connects``)."""

    async def connect(account: EmailAccount, **kw) -> FakeImapSession:
        ct = kw.get("connect_timeout_s", connect_timeout_s)
        cm = kw.get("command_timeout_s", command_timeout_s)
        server.connects.append({"account": account.name, "connect_timeout_s": ct, "command_timeout_s": cm})
        server.calls.append(("connect", account.name))
        if server.connect_error is not None:
            raise server.connect_error
        session = FakeImapSession(server, ct, cm)
        server.sessions.append(session)
        return session

    return connect
