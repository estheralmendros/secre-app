"""AioImapSession against a scripted IMAP responder on 127.0.0.1 (plain TCP; connect() itself is always TLS).

Kept small: protocol details are aioimaplib's job. These tests pin the exact command lines and how the
responses are read."""

import asyncio
import datetime as dt
import logging
import re
import socket

import pytest

from app.mail import imap
from app.mail.accounts import EmailAccount
from app.mail.imap import (
    AioImapSession,
    ImapAuthError,
    ImapError,
    ImapNoSuchFolder,
    ImapProtocolError,
    RawMessage,
    SelectInfo,
)

PASSWORD = "s3cret-pw"
HEADER = b"From: a@b.com\r\nSubject: Hola\r\n\r\n"
TEXT = b"Cuerpo del mensaje"


class Responder:
    """One scripted IMAP server. ``commands`` holds every received line without its tag."""

    def __init__(self) -> None:
        self.commands: list[str] = []
        self.replies: dict[str, bytes] = {}  # command prefix -> reply template ({tag} filled in)
        self.hang_on: tuple[str, ...] = ()
        self.idle_push: bytes | None = None
        self.drop_in_idle = False
        self.silent_done = False  # never answers DONE: a dead link after IDLE started
        self.server: asyncio.Server | None = None
        self.port = 0

    async def start(self) -> None:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self.server.close()
        await self.server.wait_closed()

    def _reply(self, tag: str, cmd: str) -> bytes:
        for prefix, template in self.replies.items():
            if cmd.startswith(prefix):
                return template.replace(b"{tag}", tag.encode())
        defaults = {
            "CAPABILITY": b"* CAPABILITY IMAP4rev1 IDLE MOVE X-GM-EXT-1\r\n{tag} OK done\r\n",
            "LOGIN": b"{tag} OK logged in\r\n",
            "SELECT": (
                b"* 3 EXISTS\r\n* OK [UIDVALIDITY 777] ok\r\n* OK [UIDNEXT 42] ok\r\n"
                b"{tag} OK [READ-WRITE] done\r\n"
            ),
            "LOGOUT": b"* BYE bye\r\n{tag} OK done\r\n",
        }
        for prefix, template in defaults.items():
            if cmd.startswith(prefix):
                return template.replace(b"{tag}", tag.encode())
        return f"{tag} OK done\r\n".encode()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"* OK ready\r\n")
        idle_tag = None
        try:
            while line := await reader.readline():
                text = line.decode().rstrip("\r\n")
                if idle_tag and text == "DONE":
                    self.commands.append("DONE")
                    if self.silent_done:
                        continue
                    writer.write(f"{idle_tag} OK idle done\r\n".encode())
                    idle_tag = None
                    continue
                tag, _, cmd = text.partition(" ")
                self.commands.append(cmd)
                if cmd.startswith(self.hang_on):
                    continue
                if cmd == "IDLE":
                    idle_tag = tag
                    writer.write(b"+ idling\r\n")
                    if self.idle_push:
                        writer.write(self.idle_push)
                    if self.drop_in_idle:
                        break
                    continue
                writer.write(self._reply(tag, cmd))
                if cmd.startswith("LOGOUT"):
                    break
        except ConnectionError:
            pass
        finally:
            writer.close()


def account(port: int) -> EmailAccount:
    return EmailAccount("t", "gmail", "127.0.0.1", "me@x.com", PASSWORD, port=port)


def run_session(script, *, setup=None, command_timeout_s=5.0):
    """Start a responder, open+login an AioImapSession, run ``script(session, responder)``."""

    async def main():
        srv = Responder()
        if setup:
            setup(srv)
        await srv.start()
        try:
            session = await AioImapSession._open(
                account(srv.port),
                connect_timeout_s=5.0,
                command_timeout_s=command_timeout_s,
                ssl_context=None,
            )
            try:
                await session.login("me@x.com", PASSWORD)
                return await script(session, srv)
            finally:
                await session.logout()
        finally:
            await srv.stop()

    return asyncio.run(main())


def test_login_select_and_capabilities():
    async def script(s, srv):
        info = await s.select("INBOX")
        return info, s.capabilities, list(srv.commands)

    info, caps, cmds = run_session(script)
    assert info == SelectInfo(777, 42)
    assert {"IDLE", "MOVE", "X-GM-EXT-1"} <= caps
    assert 'LOGIN "me@x.com" "s3cret-pw"' in cmds
    assert 'SELECT "INBOX"' in cmds


def test_select_without_uidnext():
    def setup(srv):
        srv.replies["SELECT"] = b"* OK [UIDVALIDITY 5] ok\r\n{tag} OK done\r\n"

    async def script(s, srv):
        return await s.select("INBOX")

    assert run_session(script, setup=setup) == SelectInfo(5, None)


def test_login_rejected():
    def setup(srv):
        srv.replies["LOGIN"] = b"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials\r\n"

    async def main():
        srv = Responder()
        setup(srv)
        await srv.start()
        s = await AioImapSession._open(account(srv.port), ssl_context=None)
        try:
            with pytest.raises(ImapAuthError) as exc:
                await s.login("me@x.com", PASSWORD)
            assert PASSWORD not in str(exc.value)
        finally:
            await s.logout()
            await srv.stop()

    asyncio.run(main())


def test_fetch_sends_peek_and_reads_partial_literals():
    def setup(srv):
        srv.replies["UID FETCH 12"] = (
            b'* 5 FETCH (UID 12 INTERNALDATE "09-Dec-2026 08:00:00 +0100" BODY[HEADER] {%d}\r\n%s'
            b" BODY[TEXT]<0> {%d}\r\n%s)\r\n{tag} OK done\r\n" % (len(HEADER), HEADER, len(TEXT), TEXT)
        )
        srv.replies["UID FETCH 13"] = b"{tag} OK done\r\n"

    async def script(s, srv):
        await s.select("INBOX")
        return await s.fetch(12), await s.fetch(13), list(srv.commands)

    msg, gone, cmds = run_session(script, setup=setup)
    assert msg == RawMessage(12, dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC), HEADER, TEXT)
    assert gone is None
    assert "UID FETCH 12 (UID INTERNALDATE BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.32768>)" in cmds
    assert not any(re.search(r"BODY\[|RFC822", c) for c in cmds)  # never without PEEK


def test_search_filters_below_first_uid_and_max_uid():
    def setup(srv):
        srv.replies["UID SEARCH UID 50:*"] = b"* SEARCH 41\r\n{tag} OK done\r\n"
        srv.replies["UID SEARCH UID 40:*"] = b"* SEARCH 40 41\r\n{tag} OK done\r\n"
        srv.replies["UID FETCH * (UID)"] = b"* 9 FETCH (UID 41)\r\n{tag} OK done\r\n"
        srv.replies["UID FETCH 41 (UID)"] = b"* 9 FETCH (UID 41)\r\n{tag} OK done\r\n"
        srv.replies["UID FETCH 7 (UID)"] = b"{tag} OK done\r\n"

    async def script(s, srv):
        await s.select("INBOX")
        return (
            await s.uid_search_from(50),
            await s.uid_search_from(40),
            await s.max_uid(),
            await s.uid_exists(41),
            await s.uid_exists(7),
        )

    assert run_session(script, setup=setup) == ([], [40, 41], 41, True, False)


def test_max_uid_of_an_empty_mailbox_is_zero():
    def setup(srv):
        srv.replies["UID FETCH * (UID)"] = b"{tag} OK done\r\n"

    async def script(s, srv):
        await s.select("INBOX")
        return await s.max_uid()

    assert run_session(script, setup=setup) == 0


def test_labels_and_move_command_lines():
    async def script(s, srv):
        await s.select("INBOX")
        await s.store_gmail_labels(9, add=["Newsletters"])
        await s.store_gmail_labels(9, remove=["\\Inbox"])
        await s.store_gmail_labels(9, add=['A "b"', "Facturación"], remove=["x"])
        await s.store_gmail_labels(9)
        await s.move(9, "Archive")
        return list(srv.commands)

    cmds = run_session(script)
    assert 'UID STORE 9 +X-GM-LABELS ("Newsletters")' in cmds
    assert "UID STORE 9 -X-GM-LABELS (\\Inbox)" in cmds
    assert 'UID STORE 9 +X-GM-LABELS ("A \\"b\\"" "Facturaci&APM-n")' in cmds
    assert 'UID STORE 9 -X-GM-LABELS ("x")' in cmds
    assert 'UID MOVE 9 "Archive"' in cmds
    assert sum(c.startswith("UID STORE") for c in cmds) == 4


def test_move_to_a_missing_folder():
    def setup(srv):
        srv.replies["UID MOVE"] = b"{tag} NO [TRYCREATE] Mailbox doesn't exist: Nope\r\n"

    async def script(s, srv):
        await s.select("INBOX")
        with pytest.raises(ImapNoSuchFolder):
            await s.move(9, "Nope")

    run_session(script, setup=setup)


def test_move_other_failure_is_a_plain_error():
    def setup(srv):
        srv.replies["UID MOVE"] = b"{tag} NO [OVERQUOTA] full\r\n"

    async def script(s, srv):
        await s.select("INBOX")
        with pytest.raises(ImapError) as exc:
            await s.move(9, "Archive")
        assert not isinstance(exc.value, ImapNoSuchFolder)

    run_session(script, setup=setup)


def test_folder_attributes():
    def setup(srv):
        srv.replies['LIST "" "Papelera"'] = (
            b'* LIST (\\HasNoChildren \\Trash) "/" "Papelera"\r\n{tag} OK done\r\n'
        )
        srv.replies['LIST "" "Nada"'] = b"{tag} OK done\r\n"

    async def script(s, srv):
        return await s.folder_attributes("Papelera"), await s.folder_attributes("Nada")

    assert run_session(script, setup=setup) == (frozenset({"\\hasnochildren", "\\trash"}), None)


def test_idle_returns_true_on_push_and_sends_done():
    def setup(srv):
        srv.idle_push = b"* 4 EXISTS\r\n"

    async def script(s, srv):
        await s.select("INBOX")
        result = await s.idle(5.0)
        await s.max_uid()  # the session is usable again
        return result, list(srv.commands)

    result, cmds = run_session(script, setup=setup)
    assert result is True
    assert cmds.index("IDLE") < cmds.index("DONE") < cmds.index("UID FETCH * (UID)")


def test_idle_timeout_returns_false():
    async def script(s, srv):
        await s.select("INBOX")
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        result = await s.idle(0.3)
        return result, loop.time() - t0, "DONE" in srv.commands

    result, elapsed, done = run_session(script)
    assert result is False
    assert 0.25 <= elapsed < 3
    assert done


def test_idle_fails_fast_when_the_link_drops():
    def setup(srv):
        srv.drop_in_idle = True

    async def script(s, srv):
        await s.select("INBOX")
        with pytest.raises(ImapError):
            await s.idle(30.0)

    run_session(script, setup=setup)


def test_keepalive_is_set():
    async def script(s, srv):
        sock = s._client.protocol.transport.get_extra_info("socket")
        return sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)

    assert run_session(script) != 0


def test_unanswered_command_times_out():
    def setup(srv):
        srv.hang_on = ("UID SEARCH",)

    async def script(s, srv):
        await s.select("INBOX")
        with pytest.raises(ImapError, match=r"^timeout: UID SEARCH"):
            await s.uid_search_from(1)

    run_session(script, setup=setup, command_timeout_s=0.3)


def test_logout_never_raises_even_when_the_server_is_gone():
    async def main():
        srv = Responder()
        await srv.start()
        s = await AioImapSession._open(account(srv.port), ssl_context=None, command_timeout_s=0.3)
        s._client.protocol.transport.abort()  # the link dies under the session
        await srv.stop()
        await s.logout()
        await s.logout()

    asyncio.run(main())


def test_connection_refused_is_an_imap_error():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    async def main():
        with pytest.raises(ImapError):
            await AioImapSession._open(account(port), connect_timeout_s=2.0, ssl_context=None)

    asyncio.run(main())


def test_password_never_reaches_the_logs(caplog):
    # A password with a quote and a backslash is not masked by aioimaplib's own scrubbing: this test
    # depends on the aioimaplib logger pin (WARNING) in imap.py.
    tricky = 'pa"ss\\w'
    assert logging.getLogger("aioimaplib").level == logging.WARNING
    caplog.set_level(logging.DEBUG)

    async def main():
        srv = Responder()
        await srv.start()
        try:
            s = await AioImapSession._open(
                EmailAccount("t", "gmail", "127.0.0.1", "me@x.com", tricky, port=srv.port), ssl_context=None
            )
            try:
                await s.login("me@x.com", tricky)
                await s.select("INBOX")
            finally:
                await s.logout()
        finally:
            await srv.stop()
        assert any(c.startswith("LOGIN") for c in srv.commands)

    asyncio.run(main())
    assert tricky not in caplog.text and "s3cret" not in caplog.text
    assert imap.CONNECT_TIMEOUT_S == 30 and imap.COMMAND_TIMEOUT_S == 60


def test_cancelling_idle_on_a_dead_link_raises_cancelled_error_promptly():
    """DONE is never answered (no FIN): cancel() must not turn into ImapError nor wait for DONE."""

    def setup(srv):
        srv.silent_done = True

    async def script(s, srv):
        await s.select("INBOX")
        task = asyncio.create_task(s.idle(30.0))
        await asyncio.sleep(0.2)
        task.cancel()
        loop = asyncio.get_running_loop()
        started = loop.time()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2.0)  # command timeout is 5 s: it must not wait for DONE
        assert loop.time() - started < 1.0
        assert s._lost

    run_session(script, setup=setup, command_timeout_s=5.0)


def test_cancelling_idle_aborts_the_transport():
    async def script(s, srv):
        await s.select("INBOX")
        task = asyncio.create_task(s.idle(30.0))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert s._client.protocol.transport is None or s._client.protocol.transport.is_closing()

    run_session(script)


def _login_reply(text: bytes):
    def setup(srv):
        srv.replies["LOGIN"] = b"{tag} " + text + b"\r\n"

    return setup


@pytest.mark.parametrize(
    ("reply", "auth"),
    [
        (b"NO [AUTHENTICATIONFAILED] Invalid credentials", True),
        (b"NO [AUTHORIZATIONFAILED] nope", True),
        (b"NO Invalid credentials", True),
        (b"NO [UNAVAILABLE] try later", False),
        (b"NO [LIMIT] too many connections", False),
        (b"BAD command unknown", False),
    ],
)
def test_login_errors_are_auth_errors_only_for_credential_rejections(reply, auth):
    async def main():
        srv = Responder()
        _login_reply(reply)(srv)
        await srv.start()
        s = await AioImapSession._open(account(srv.port), ssl_context=None)
        try:
            with pytest.raises(ImapError) as exc:
                await s.login("me@x.com", PASSWORD)
            assert isinstance(exc.value, ImapAuthError) is auth
            assert PASSWORD not in str(exc.value)
        finally:
            await s.logout()
            await srv.stop()

    asyncio.run(main())


@pytest.mark.parametrize("bad", ["a\r\nb", "a\nb", "a\x00b", "a\x7fb"])
@pytest.mark.parametrize("field", ["user", "password"])
def test_login_rejects_control_characters_without_sending_anything(field, bad):
    async def script(s, srv):
        args = {"user": "me@x.com", "password": PASSWORD}
        args[field] = bad
        before = len(srv.commands)
        with pytest.raises(ImapAuthError) as exc:
            await s.login(args["user"], args["password"])
        assert str(exc.value) == "invalid characters in credentials"
        assert len(srv.commands) == before

    async def main():
        srv = Responder()
        await srv.start()
        s = await AioImapSession._open(account(srv.port), ssl_context=None)
        try:
            await script(s, srv)
        finally:
            await s.logout()
            await srv.stop()

    asyncio.run(main())


def test_max_uid_no_answer_is_empty_only_when_select_reported_zero_exists():
    def empty(srv):
        srv.replies["SELECT"] = b"* 0 EXISTS\r\n* OK [UIDVALIDITY 5] ok\r\n{tag} OK [READ-WRITE] done\r\n"
        srv.replies["UID FETCH * (UID)"] = b"{tag} NO nothing to fetch\r\n"

    def busy(srv):
        srv.replies["UID FETCH * (UID)"] = b"{tag} NO [UNAVAILABLE] try later\r\n"

    async def zero(s, srv):
        await s.select("INBOX")
        return await s.max_uid()

    async def raises(s, srv):
        await s.select("INBOX")  # default SELECT: 3 EXISTS
        with pytest.raises(ImapError):
            await s.max_uid()

    assert run_session(zero, setup=empty) == 0
    run_session(raises, setup=busy)


def test_server_no_and_bad_are_protocol_errors_but_timeouts_are_not():
    def setup(srv):
        srv.replies["UID STORE"] = b"{tag} NO [CANNOT] nope\r\n"
        srv.replies["UID SEARCH"] = b"{tag} BAD syntax\r\n"
        srv.hang_on = ("LIST",)

    async def script(s, srv):
        await s.select("INBOX")
        with pytest.raises(ImapProtocolError):
            await s.store_gmail_labels(1, add=["A"])
        with pytest.raises(ImapProtocolError):
            await s.uid_search_from(1)
        with pytest.raises(ImapError) as exc:
            await s.folder_attributes("X")
        assert not isinstance(exc.value, ImapProtocolError)
        assert issubclass(ImapNoSuchFolder, ImapProtocolError)

    run_session(script, setup=setup, command_timeout_s=0.3)


@pytest.mark.parametrize("stamp", [b'INTERNALDATE "garbage"', b""])
def test_a_bad_or_missing_internaldate_gives_none(stamp):
    def setup(srv):
        srv.replies["UID FETCH 12"] = (
            b"* 5 FETCH (UID 12 %s BODY[HEADER] {%d}\r\n%s BODY[TEXT]<0> {%d}\r\n%s)\r\n{tag} OK done\r\n"
            % (stamp, len(HEADER), HEADER, len(TEXT), TEXT)
        )

    async def script(s, srv):
        await s.select("INBOX")
        return await s.fetch(12)

    msg = run_session(script, setup=setup)
    assert msg == RawMessage(12, None, HEADER, TEXT)


def test_commands_on_a_lost_link_fail_fast():
    async def script(s, srv):
        await s.select("INBOX")
        s._lost = True  # what conn_lost_cb does
        loop = asyncio.get_running_loop()
        started = loop.time()
        with pytest.raises(ImapError, match="^connection lost$"):
            await s.uid_search_from(1)
        assert loop.time() - started < 0.5

    run_session(script, command_timeout_s=5.0)
