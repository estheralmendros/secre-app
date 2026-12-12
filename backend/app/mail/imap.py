"""IMAP seam (specs/email-triage/prd2.md section 1).

Everything above this module talks to the ``ImapSession`` protocol, never to aioimaplib. ``AioImapSession`` is
the only aioimaplib user. Error text is short, English and free of secrets: server response text is cut to
200 characters and command arguments are never formatted into it.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import socket
import ssl
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import aioimaplib

from app.mail.accounts import EmailAccount
from app.mail.imap_utf7 import encode as utf7_encode

# aioimaplib logs every sent line at DEBUG; scrubbing is its job, not ours to rely on.
logging.getLogger("aioimaplib").setLevel(logging.WARNING)
log = logging.getLogger(__name__)

CONNECT_TIMEOUT_S = 30.0
COMMAND_TIMEOUT_S = 60.0
MAX_TEXT_BYTES = 32768
MAX_ERROR_TEXT = 200

_FETCH_ITEMS = f"(UID INTERNALDATE BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.{MAX_TEXT_BYTES}>)"
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


class ImapError(Exception):
    """Protocol/connection failure; ``str()`` is short, English, no secrets."""


class ImapProtocolError(ImapError):
    """The server answered a command with NO or BAD: the link itself is fine (not worth a reconnect)."""


class ImapAuthError(ImapError):
    """LOGIN rejected for credentials: [AUTHENTICATIONFAILED], [AUTHORIZATIONFAILED] or NO without a code.

    Other refusals ([UNAVAILABLE], [LIMIT], BAD, ...) are plain ``ImapError`` (documented deviation from
    prd2, which maps every NO/BAD on LOGIN to this class): they are transient, not a password problem."""


class ImapNoSuchFolder(ImapProtocolError):
    """MOVE answered NO [TRYCREATE] or "doesn't exist"."""


@dataclass(frozen=True)
class SelectInfo:
    uidvalidity: int
    uidnext: int | None  # from the SELECT response, None if the server omitted it


@dataclass(frozen=True)
class RawMessage:
    uid: int
    internaldate: dt.datetime | None  # aware, UTC; None when the server's value is missing or unparseable
    header: bytes  # BODY.PEEK[HEADER]
    text: bytes  # BODY.PEEK[TEXT]<0.MAX_TEXT_BYTES>


class ImapSession(Protocol):
    capabilities: frozenset[str]  # upper-case, after login

    async def login(self, user: str, password: str) -> None: ...
    async def select(self, folder: str) -> SelectInfo: ...
    async def uid_search_from(self, first_uid: int) -> list[int]: ...  # ascending
    async def max_uid(self) -> int: ...  # 0 if empty
    async def fetch(self, uid: int) -> RawMessage | None: ...  # None when the UID no longer exists
    async def uid_exists(self, uid: int) -> bool: ...
    async def idle(self, timeout_s: float) -> bool: ...  # True if EXISTS/RECENT was pushed
    async def store_gmail_labels(
        self, uid: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()
    ) -> None: ...
    async def move(self, uid: int, folder: str) -> None: ...  # UID MOVE (RFC 6851)
    async def folder_attributes(self, folder: str) -> frozenset[str] | None: ...  # lower-cased LIST flags
    async def logout(self) -> None: ...  # never raises


class ImapConnect(Protocol):
    """Opens a session (not yet logged in). The timeouts are optional; the mailbox client passes its own."""

    def __call__(
        self,
        account: EmailAccount,
        *,
        connect_timeout_s: float = ...,
        command_timeout_s: float = ...,
    ) -> Awaitable[ImapSession]: ...


def _text(response: Any) -> str:
    """The tagged completion text of a response, cut for error messages."""
    line = response.lines[-1] if response.lines else b""
    return bytes(line).decode("utf-8", "replace")[:MAX_ERROR_TEXT]


def _quote(s: str) -> str:
    return aioimaplib.quoted(utf7_encode(s))


def _label(label: str) -> str:
    return "\\Inbox" if label == "\\Inbox" else _quote(label)


def _internaldate(raw: str) -> dt.datetime | None:
    """``None`` when unparseable: the caller falls back to its clock instead of failing the message."""
    m = re.fullmatch(r"\s*(\d{1,2})-([A-Za-z]{3})-(\d{4}) (\d\d):(\d\d):(\d\d) ([+-])(\d\d)(\d\d)", raw)
    if not m or m.group(2).title() not in _MONTHS:
        return None
    day, mon, year, hh, mm, ss, sign, oh, om = m.groups()
    offset = dt.timedelta(hours=int(oh), minutes=int(om)) * (1 if sign == "+" else -1)
    try:
        local = dt.datetime(
            int(year), _MONTHS[mon.title()], int(day), int(hh), int(mm), int(ss), tzinfo=dt.UTC
        )
        return local - offset
    except (ValueError, OverflowError):
        return None


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_LOST = [b"connection lost"]  # sentinel pushed on the IDLE queue when the transport closes


class AioImapSession:
    """``ImapSession`` over aioimaplib. Build it with ``connect()`` (TLS) or ``_open`` (tests).

    This class uses aioimaplib internals (``_client_task``, ``protocol.idle_queue``,
    ``protocol.capability()``, ``protocol.search()``, ``protocol.transport``). They are tied to
    ``aioimaplib==2.0.3`` (see ``constraints.txt``) and guarded by the loopback tests in
    ``tests/test_mail_imap_adapter.py``: re-run them on every aioimaplib bump."""

    def __init__(self, client: aioimaplib.IMAP4, command_timeout_s: float) -> None:
        self._client = client
        self._timeout = command_timeout_s
        self._logged_out = False
        self._lost = False
        self._exists: int | None = None  # EXISTS count of the last SELECT
        self.capabilities: frozenset[str] = frozenset()

    @classmethod
    async def _open(
        cls,
        account: EmailAccount,
        *,
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
        command_timeout_s: float = COMMAND_TIMEOUT_S,
        ssl_context: ssl.SSLContext | None,
    ) -> AioImapSession:
        """``ssl_context=None`` means plain TCP: for the loopback test only, ``connect()`` always uses TLS."""
        holder: list[AioImapSession] = []

        def lost(_exc: Exception | None) -> None:
            if holder:
                holder[0]._lost = True
                holder[0]._client.protocol.idle_queue.put_nowait(_LOST)

        client = aioimaplib.IMAP4(
            account.host, account.port, timeout=connect_timeout_s, conn_lost_cb=lost, ssl_context=ssl_context
        )
        session = cls(client, command_timeout_s)
        holder.append(session)
        try:
            await client.wait_hello_from_server()
        except BaseException as exc:
            session._abort()  # also on cancellation: the transport must not leak
            if isinstance(exc, TimeoutError):
                raise ImapError("timeout: connect") from None
            if isinstance(exc, Exception):
                raise ImapError(
                    f"connect failed: {type(exc).__name__}: {str(exc)[:MAX_ERROR_TEXT]}"
                ) from None
            raise
        client.timeout = command_timeout_s
        session._set_keepalive()
        return session

    def _abort(self) -> None:
        transport = self._client.protocol.transport
        if transport is not None:
            transport.close()
        self._client._client_task.cancel()

    def _set_keepalive(self) -> None:
        transport = self._client.protocol.transport
        sock = transport.get_extra_info("socket") if transport is not None else None
        if sock is None:
            return
        options: list[tuple[int, int, int]] = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)]
        for name, value in (("TCP_KEEPIDLE", 60), ("TCP_KEEPINTVL", 15), ("TCP_KEEPCNT", 4)):
            if hasattr(socket, name):
                options.append((socket.IPPROTO_TCP, getattr(socket, name), value))
        for level, opt, value in options:
            try:
                sock.setsockopt(level, opt, value)
            except (OSError, AttributeError, ValueError) as exc:
                log.debug("imap keepalive option %s not set: %s", opt, exc)

    async def _run(self, label: str, awaitable: Awaitable[Any]) -> Any:
        """Await one command under the command timeout; failures become ``ImapError``."""
        if self._lost:
            if hasattr(awaitable, "close"):
                awaitable.close()  # never awaited: avoid the "coroutine was never awaited" warning
            raise ImapError("connection lost")
        try:
            async with asyncio.timeout(self._timeout):
                return await awaitable
        except (TimeoutError, aioimaplib.CommandTimeout):
            raise ImapError(f"timeout: {label}") from None
        except aioimaplib.AioImapException as exc:
            raise ImapError(f"{label} failed: {str(exc)[:MAX_ERROR_TEXT]}") from None
        except ValueError:
            raise ImapError(f"{label}: invalid argument") from None
        except OSError as exc:
            raise ImapError(f"{label}: connection error ({type(exc).__name__})") from None

    @staticmethod
    def _ok(label: str, response: Any) -> None:
        if response.result != "OK":
            raise ImapProtocolError(f"{label} failed: {response.result} {_text(response)}")

    async def login(self, user: str, password: str) -> None:
        if _CONTROL_CHARS.search(user) or _CONTROL_CHARS.search(password):
            raise ImapAuthError("invalid characters in credentials")  # never echo the values
        response = await self._run("LOGIN", self._client.login(aioimaplib.quoted(user), password))
        if response.result != "OK":
            text = _text(response)
            code = re.match(r"\s*\[([A-Za-z-]+)", text)
            credentials = response.result == "NO" and (
                code is None or code.group(1).upper() in ("AUTHENTICATIONFAILED", "AUTHORIZATIONFAILED")
            )
            error = ImapAuthError if credentials else ImapProtocolError
            raise error(f"login rejected: {response.result} {text}")
        await self._run("CAPABILITY", self._client.protocol.capability())
        self.capabilities = frozenset(
            c.strip().upper() for c in self._client.protocol.capabilities if c.strip()
        )

    async def select(self, folder: str) -> SelectInfo:
        response = await self._run("SELECT", self._client.select(_quote(folder)))
        self._ok("SELECT", response)
        blob = b"\n".join(bytes(line) for line in response.lines)
        exists = re.search(rb"(?m)^\s*(\d+) EXISTS\b", blob)
        self._exists = int(exists.group(1)) if exists else None
        validity = re.search(rb"\[UIDVALIDITY (\d+)\]", blob)
        if not validity:
            raise ImapError("SELECT failed: no UIDVALIDITY in the response")
        nxt = re.search(rb"\[UIDNEXT (\d+)\]", blob)
        return SelectInfo(int(validity.group(1)), int(nxt.group(1)) if nxt else None)

    async def uid_search_from(self, first_uid: int) -> list[int]:
        response = await self._run(
            "UID SEARCH", self._client.protocol.search(f"UID {first_uid}:*", charset=None, by_uid=True)
        )
        self._ok("UID SEARCH", response)
        uids = [
            int(n)
            for line in response.lines
            if re.fullmatch(rb"[\d\s]*", bytes(line))
            for n in bytes(line).split()
        ]
        return sorted(u for u in set(uids) if u >= first_uid)  # n:* always includes the highest UID

    async def max_uid(self) -> int:
        response = await self._run("UID FETCH", self._client.uid("FETCH", "*", "(UID)"))
        if response.result == "NO" and self._exists == 0:  # some servers refuse '*' on an empty mailbox
            return 0
        self._ok("UID FETCH", response)
        uids = [int(m.group(1)) for line in response.lines if (m := re.search(rb"\bUID (\d+)", bytes(line)))]
        return max(uids, default=0)

    async def fetch(self, uid: int) -> RawMessage | None:
        response = await self._run("UID FETCH", self._client.uid("FETCH", str(uid), _FETCH_ITEMS))
        self._ok("UID FETCH", response)
        found = False
        internaldate: dt.datetime | None = None
        sections: dict[str, bytes] = {}
        section: str | None = None
        for line in response.lines:
            if isinstance(line, bytearray):  # a literal: belongs to the section named just before it
                if section:
                    sections[section] = bytes(line)
                section = None
                continue
            if m := re.search(rb"\bUID (\d+)", line):
                found = found or int(m.group(1)) == uid
            if m := re.search(rb'INTERNALDATE "([^"]+)"', line):
                internaldate = _internaldate(m.group(1).decode("ascii", "replace"))
            tail = re.search(rb"BODY\[(HEADER|TEXT)\](?:<\d+>)? \{\d+\}$", line)
            section = tail.group(1).decode() if tail else None
        if not found:
            return None
        return RawMessage(uid, internaldate, sections.get("HEADER", b""), sections.get("TEXT", b""))

    async def uid_exists(self, uid: int) -> bool:
        response = await self._run("UID FETCH", self._client.uid("FETCH", str(uid), "(UID)"))
        self._ok("UID FETCH", response)
        return any(
            (m := re.search(rb"\bUID (\d+)", bytes(line))) and int(m.group(1)) == uid
            for line in response.lines
        )

    async def idle(self, timeout_s: float) -> bool:
        queue = self._client.protocol.idle_queue
        while not queue.empty():  # stale pushes from a previous IDLE
            queue.get_nowait()
        await self._run("IDLE", self._client.idle_start(timeout=timeout_s))
        pushed = False
        cancelled = False
        try:
            deadline = asyncio.get_running_loop().time() + timeout_s
            while not pushed:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                try:
                    push = await self._client.wait_server_push(timeout=remaining)
                except TimeoutError:
                    break
                if push is _LOST:
                    raise ImapError("connection lost during IDLE")
                if push == aioimaplib.aioimaplib.STOP_WAIT_SERVER_PUSH:
                    break
                pushed = self._is_new_mail(push)
        except asyncio.CancelledError:
            # Shutdown: never wait for DONE (the link may be dead). Drop the transport and re-raise.
            cancelled = True
            self._lost = True
            self._abort()
            raise
        finally:
            if not cancelled:
                await self._idle_done()
        while not queue.empty():  # pushes that raced with DONE
            pushed = pushed or self._is_new_mail(queue.get_nowait())
        return pushed

    @staticmethod
    def _is_new_mail(push: Sequence[bytes]) -> bool:
        return any(re.match(rb"\d+ (EXISTS|RECENT)\b", bytes(line)) for line in push)

    async def _idle_done(self) -> None:
        if self._lost:  # nobody to send DONE to
            return
        try:
            await self._run("IDLE DONE", self._finish_idle())
        except asyncio.CancelledError:
            self._lost = True
            self._abort()
            raise
        except ImapError:
            if not self._logged_out:
                raise

    async def _finish_idle(self) -> None:
        if self._client.has_pending_idle():
            self._client.idle_done()
            while self._client.has_pending_idle():
                await asyncio.sleep(0.005)

    async def store_gmail_labels(
        self, uid: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()
    ) -> None:
        for sign, labels in (("+", add), ("-", remove)):
            if not labels:
                continue
            args = ("(" + " ".join(_label(x) for x in labels) + ")",)
            response = await self._run(
                "UID STORE", self._client.uid("STORE", str(uid), f"{sign}X-GM-LABELS", *args)
            )
            self._ok("UID STORE", response)

    async def move(self, uid: int, folder: str) -> None:
        response = await self._run("UID MOVE", self._client.uid("MOVE", str(uid), _quote(folder)))
        if response.result != "OK":
            text = _text(response)
            if "TRYCREATE" in text.upper() or re.search(r"does(?: not|n't) exist", text, re.IGNORECASE):
                raise ImapNoSuchFolder(f"folder does not exist: {response.result} {text}")
            raise ImapProtocolError(f"UID MOVE failed: {response.result} {text}")

    async def folder_attributes(self, folder: str) -> frozenset[str] | None:
        response = await self._run("LIST", self._client.list('""', _quote(folder)))
        self._ok("LIST", response)
        wanted = utf7_encode(folder)
        entries: list[tuple[str, frozenset[str]]] = []
        for line in response.lines[:-1]:
            m = re.match(rb'\(([^)]*)\)\s+(?:"(?:[^"\\]|\\.)?"|NIL)\s+(.+)$', bytes(line))
            if not m:
                continue
            name = m.group(2).decode("utf-8", "replace").strip()
            if name.startswith('"') and name.endswith('"') and len(name) >= 2:
                name = re.sub(r"\\(.)", r"\1", name[1:-1])
            flags = frozenset(f.lower() for f in m.group(1).decode("ascii", "replace").split())
            entries.append((name, flags))
        for name, flags in entries:
            if name == wanted:
                return flags
        return entries[0][1] if len(entries) == 1 else None

    async def logout(self) -> None:
        self._logged_out = True
        if not self._lost:
            try:
                async with asyncio.timeout(min(self._timeout, 10.0)):
                    await self._client.logout()
            except Exception as exc:
                log.debug("imap logout failed: %s", type(exc).__name__)
            finally:
                self._abort_quietly()  # also when cancelled: the transport must not leak
        else:
            self._abort_quietly()

    def _abort_quietly(self) -> None:
        try:
            self._abort()
        except Exception as exc:
            log.debug("imap close failed: %s", type(exc).__name__)


async def connect(
    account: EmailAccount,
    *,
    connect_timeout_s: float = CONNECT_TIMEOUT_S,
    command_timeout_s: float = COMMAND_TIMEOUT_S,
) -> ImapSession:
    """The default ``ImapConnect``: TLS to ``account.host:port`` (login is the caller's job)."""
    return await AioImapSession._open(
        account,
        connect_timeout_s=connect_timeout_s,
        command_timeout_s=command_timeout_s,
        ssl_context=ssl.create_default_context(),
    )
