"""MailboxClient: lazy session, checks, label/move/archive rules, cancellation (prd2.md section 7)."""

from __future__ import annotations

import asyncio

import pytest

from app.mail.imap import ImapError, ImapNoSuchFolder, ImapProtocolError
from app.mail.mailbox import (
    MAILBOX_COMMAND_TIMEOUT_S,
    MAILBOX_CONNECT_TIMEOUT_S,
    EmailRef,
    MailboxClient,
    MailboxError,
)
from app.mail.service import EmailTimings
from tests.fake_imap import FakeImapServer, fake_connect, make_account

real_sleep = asyncio.sleep


def build(provider="gmail", *, archive_folder=None, idle_close=300.0, **server_kw):
    server = FakeImapServer(**server_kw)
    account = make_account("personal", provider, archive_folder=archive_folder)
    client = MailboxClient(account, fake_connect(server), EmailTimings(mailbox_idle_close_s=idle_close))
    return server, client


def run(coro):
    return asyncio.run(coro)


async def until(pred, timeout=2.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not pred():
        assert loop.time() < end, "condition not reached in time"
        await real_sleep(0.005)


def ref(server, uid):
    return EmailRef(server.uidvalidity, uid)


def test_timeouts_are_10_seconds_and_passed_to_connect():
    assert MAILBOX_CONNECT_TIMEOUT_S == 10 and MAILBOX_COMMAND_TIMEOUT_S == 10
    server, client = build()
    uid = server.add_message()

    async def main():
        await client.add_label(ref(server, uid), "Facturas")
        await client.close()

    run(main())
    assert server.connects == [{"account": "personal", "connect_timeout_s": 10, "command_timeout_s": 10}]


def test_session_is_reused_then_closed_when_idle_then_reopened():
    server, client = build(idle_close=0.05)
    uid = server.add_message()

    async def main():
        await client.add_label(ref(server, uid), "A")
        await client.add_label(ref(server, uid), "B")
        assert len(server.sessions) == 1 and not server.sessions[0].closed
        await until(lambda: server.sessions[0].closed)
        await client.add_label(ref(server, uid), "C")
        assert len(server.sessions) == 2
        await client.close()

    run(main())
    assert server.sessions[1].closed


def test_gmail_label_keeps_the_message_in_inbox_and_archive_removes_only_inbox():
    server, client = build()
    uid = server.add_message()

    async def main():
        await client.add_label(ref(server, uid), "Newsletters")
        assert server.inbox[uid].labels == {"\\Inbox", "Newsletters"}
        assert await client.archive(ref(server, uid)) is None
        await client.close()

    run(main())
    assert uid not in server.inbox
    stored = [m for f in server.folders.values() for m in f.values()][0]
    assert stored.labels == {"Newsletters"}
    assert server.calls_named("move") == []


def test_plain_imap_label_is_refused_before_connecting():
    server, client = build("imap")
    uid = server.add_message()

    async def main():
        with pytest.raises(MailboxError, match="^labels need a gmail account; use email.move$"):
            await client.add_label(ref(server, uid), "X")
        await client.close()

    run(main())
    assert server.connects == []


def test_plain_imap_archive_moves_to_archive_and_never_expunges_or_flags():
    server, client = build("imap")
    server.add_folder("Archive")
    uid = server.add_message()

    async def main():
        assert await client.archive(ref(server, uid)) == "Archive"
        await client.close()

    run(main())
    assert uid in server.folders["Archive"] and uid not in server.inbox
    assert {c[0] for c in server.calls} <= {
        "connect",
        "login",
        "select",
        "uid_exists",
        "folder_attributes",
        "move",
        "logout",
    }
    assert server.all_flags() == set()


def test_archive_uses_the_configured_folder():
    server, client = build("imap", archive_folder="Old")
    server.add_folder("Old")
    uid = server.add_message()

    async def main():
        assert await client.archive(ref(server, uid)) == "Old"
        await client.close()

    run(main())


def test_move_without_the_move_capability_is_an_error():
    server, client = build("imap")
    server.no_move()
    server.add_folder("Archive")
    uid = server.add_message()

    async def main():
        with pytest.raises(MailboxError, match=r"^server does not support MOVE \(RFC 6851\)$"):
            await client.move(ref(server, uid), "Archive")
        await client.close()

    run(main())
    assert server.calls_named("move") == [] and uid in server.inbox


def test_missing_uid_changed_uidvalidity_and_missing_folder_errors():
    server, client = build("imap")
    uid = server.add_message()

    async def main():
        with pytest.raises(MailboxError, match="^message is no longer in INBOX$"):
            await client.move(ref(server, 999), "Archive")
        with pytest.raises(MailboxError, match="^mailbox UIDVALIDITY changed$"):
            await client.move(EmailRef(server.uidvalidity + 1, uid), "Archive")
        with pytest.raises(MailboxError, match="^folder does not exist: Nope$"):
            await client.move(ref(server, uid), "Nope")
        await client.close()

    run(main())
    # the UIDVALIDITY mismatch is re-checked once on a fresh session; the other checks keep the session
    assert len(server.sessions) == 2
    assert server.calls_named("move") == []


def test_a_no_such_folder_answer_to_move_is_the_folder_error():
    server, client = build("imap")
    server.add_folder("Archive")
    uid = server.add_message()

    async def main():
        await client.move(ref(server, uid), "Archive")  # opens the session
        session = server.sessions[0]
        server.add_message()

        async def bad_move(u, f):
            raise ImapNoSuchFolder("[TRYCREATE]")

        session.move = bad_move
        with pytest.raises(MailboxError, match="^folder does not exist: Archive$"):
            await client.move(ref(server, 2), "Archive")
        await client.close()

    run(main())


def test_a_dropped_connection_is_retried_once_transparently():
    server, client = build()
    uid = server.add_message()

    async def main():
        await client.add_label(ref(server, uid), "A")
        server.drop_on_command(1)
        await client.add_label(ref(server, uid), "B")
        await client.close()

    run(main())
    assert len(server.sessions) == 2 and server.inbox[uid].labels >= {"A", "B"}


def test_a_second_failure_is_an_imap_error_and_a_fresh_session_is_not_retried():
    server, client = build()
    uid = server.add_message()

    async def main():
        await client.add_label(ref(server, uid), "A")
        server.connect_error = OSError("network unreachable")
        server.sessions[0].dead = True
        with pytest.raises(MailboxError, match="^imap error: network unreachable$"):
            await client.add_label(ref(server, uid), "B")
        await client.close()

    run(main())


def test_login_failure_is_reported_without_the_password():
    server, client = build()
    server.auth_error = True
    server.echo_password = True
    uid = server.add_message()

    async def main():
        with pytest.raises(MailboxError, match="^login failed$"):
            await client.add_label(ref(server, uid), "A")
        await client.close()

    run(main())
    assert not server.open_sessions


@pytest.mark.parametrize("attr", ["\\Trash", "\\Junk"])
def test_move_to_a_trash_or_junk_folder_is_refused_whatever_its_name(attr):
    server, client = build("imap")
    server.add_folder("Papelera", attr)
    uid = server.add_message()

    async def main():
        with pytest.raises(MailboxError, match="^destination is a trash or spam folder: Papelera$"):
            await client.move(ref(server, uid), "Papelera")
        await client.close()

    run(main())
    assert server.calls_named("move") == []


def test_archive_folder_pointing_at_a_trash_folder_is_refused():
    server, client = build("imap", archive_folder="Papelera")
    server.add_folder("Papelera", "\\Trash")
    uid = server.add_message()

    async def main():
        with pytest.raises(MailboxError, match="^destination is a trash or spam folder: Papelera$"):
            await client.archive(ref(server, uid))
        await client.close()

    run(main())
    assert server.calls_named("move") == []


def test_cancelling_in_the_middle_of_move_releases_the_lock_and_reconnects_next_time():
    server, client = build("imap")
    server.add_folder("Archive")
    uid = server.add_message()
    uid2 = server.add_message()

    async def main():
        server.hang_command("move")
        task = asyncio.create_task(client.move(ref(server, uid), "Archive"))
        await until(lambda: server.calls_named("move"))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not client._lock.locked()
        await client.move(ref(server, uid2), "Archive")
        assert len(server.sessions) == 2
        assert server.sessions[0].closed or await until(lambda: server.sessions[0].closed) is None
        await client.close()
        assert not client._background

    run(main())
    assert not server.open_sessions
    assert uid2 in server.folders["Archive"]


def test_the_idle_close_timer_waits_for_a_running_command():
    server, client = build("imap", idle_close=0.02)
    server.add_folder("Archive")
    uid = server.add_message()
    uid2 = server.add_message()

    async def main():
        await client.move(ref(server, uid), "Archive")  # arms the timer
        gate = server.block("move")
        task = asyncio.create_task(client.move(ref(server, uid2), "Archive"))
        await until(lambda: len(server.calls_named("move")) == 2)
        await real_sleep(0.1)  # the timer's deadline passes while the command holds the lock
        assert not server.sessions[0].closed
        gate.set()
        await task
        assert uid2 in server.folders["Archive"]
        await until(lambda: server.sessions[0].closed)
        await client.close()

    run(main())
    assert len(server.sessions) == 1


def test_close_is_idempotent_and_leaves_no_tasks():
    server, client = build()
    uid = server.add_message()

    async def main():
        await client.add_label(ref(server, uid), "A")
        await client.close()
        await client.close()
        others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert others == []

    run(main())


# ---- review-1 fixes ------------------------------------------------------------------------------------


def test_a_closed_client_refuses_commands_and_opens_nothing():
    server, client = build()
    uid = server.add_message()

    async def main():
        await client.close()
        with pytest.raises(MailboxError, match="^mailbox client closed$"):
            await client.add_label(ref(server, uid), "A")
        assert client._timer is None
        others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert others == []

    run(main())
    assert server.sessions == []


def test_a_uidvalidity_mismatch_on_a_reused_session_is_rechecked_on_a_fresh_one():
    server, client = build("imap")
    uid = server.add_message()

    async def main():
        server.add_folder("Archive")
        await client.move(ref(server, uid), "Archive")  # opens a session at uidvalidity 1
        uid2 = server.add_message()
        server.uidvalidity = 2  # a real UIDVALIDITY change the old session never saw
        await client.move(EmailRef(2, uid2), "Archive")  # fresh session sees 2: succeeds
        with pytest.raises(MailboxError, match="^mailbox UIDVALIDITY changed$"):
            await client.move(EmailRef(3, uid2), "Archive")
        await client.close()

    run(main())
    assert len(server.sessions) == 3 and server.sessions[0].closed


def test_a_server_no_is_an_error_without_dropping_or_retrying_the_session():
    server, client = build()
    uid = server.add_message()

    async def main():
        await client.add_label(ref(server, uid), "A")
        server.fail_next("store_gmail_labels", ImapProtocolError("UID STORE failed: NO [CANNOT] nope"))
        with pytest.raises(MailboxError, match="^imap error: UID STORE failed: NO"):
            await client.add_label(ref(server, uid), "B")
        await client.add_label(ref(server, uid), "C")  # same healthy session
        await client.close()

    run(main())
    assert len(server.sessions) == 1
    assert len(server.calls_named("store_gmail_labels")) == 3


def test_a_timeout_on_a_reused_session_still_reconnects_and_retries():
    server, client = build()
    uid = server.add_message()

    async def main():
        await client.add_label(ref(server, uid), "A")
        server.fail_next("store_gmail_labels", ImapError("timeout: UID STORE"))
        await client.add_label(ref(server, uid), "B")
        await client.close()

    run(main())
    assert len(server.sessions) == 2 and server.inbox[uid].labels >= {"A", "B"}
