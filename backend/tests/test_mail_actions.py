"""Email actions through the runner with the fake IMAP server (specs/email-triage/prd3.md sections 2-3)."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import json
import logging
import sqlite3
import threading
import time

import httpx
import pytest
import respx

from app.api.deps import db_slot
from app.bus import Event
from app.mail import lookup, store
from app.mail.accounts import load_accounts
from app.mail.service import EmailService, EmailTimings
from app.main import create_app
from app.rules.model import RuleError, parse_rule
from app.timeutil import iso_utc
from tests.fake_imap import FakeImapServer, fake_connect
from tests.rules_helpers import registry_with_actions
from tests.rules_runtime import EVENT_TS, handle, rule_text, runs

NTFY = "http://127.0.0.1:8002"
ACCOUNTS = """\
accounts:
  - name: personal
    provider: gmail
    host: imap.gmail.com
    user: yo@gmail.com
    password: "pw-personal"
  - name: work
    provider: imap
    host: imap.work.example
    user: yo@work.example
    password: "pw-work"
"""
IMAP_ACCOUNTS = ACCOUNTS.replace("provider: imap\n", "provider: imap\n    archive_folder: Archivo\n")


def attach_email(app, path, server):
    """The lifespan builds the EmailService; these tests run without it, so wire it by hand (no watchers)."""
    app.state.services["email"] = EmailService(
        load_accounts(path),
        pool=app.state.pool,
        db_slot=lambda: db_slot(app),
        bus=app.state.bus,
        notifier=app.state.notifier,
        clock=app.state.clock,
        timings=EmailTimings(),
        connect=fake_connect(server),
    )


def build(settings, clock, tmp_path, server, then, *, accounts=ACCOUNTS, extra="", registry=None):
    path = tmp_path / "accounts.yml"
    if accounts is not None:
        path.write_text(accounts, encoding="utf-8")
    s = dataclasses.replace(settings, email_accounts_path=path)
    s.rules_dir.mkdir(parents=True, exist_ok=True)
    (s.rules_dir / "r.yml").write_text(rule_text("r", then=then, extra=extra), encoding="utf-8")
    app = create_app(s, clock, registry or registry_with_actions(), imap_connect=fake_connect(server))
    attach_email(app, path, server)
    app.state.rules.reload()
    return app


def add_row(conn, server, *, account="personal", folder_msg=True, **cols):
    uid = server.add_message(subject="Oferta", from_name="Tienda") if folder_msg else 99
    values = {
        "account": account,
        "uidvalidity": server.uidvalidity,
        "uid": uid,
        "from_addr": "t@shop.example",
        "from_name": "Tienda",
        "subject": "Oferta",
        "level": "noise",
        "reason": "newsletter",
        "received_at": "2026-12-09T06:00:00Z",
        "ingested_at": "2026-12-09T06:01:00Z",
    }
    values.update(cols)
    cur = conn.execute(
        f"INSERT INTO emails({','.join(values)}) VALUES ({','.join('?' * len(values))})",
        tuple(values.values()),
    )
    return cur.lastrowid


def event(email_id, device_id=None, **extra):
    data = {"email_id": email_id, "subject": "Oferta", "from_name": "Tienda", **extra}
    return Event(type="email.received", ts=EVENT_TS, device_id=device_id, data=data)


def row(conn, email_id):
    return dict(conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone())


def only_run(conn):
    (r,) = runs(conn)
    return r


def action(r):
    return r["result"]["actions"][0]


def run(settings, clock, tmp_path, conn, then, ev_fn=None, *, server=None, accounts=ACCOUNTS, **row_kw):
    server = server or FakeImapServer()
    eid = add_row(conn, server, account=row_kw.pop("account", "personal"), **row_kw)
    app = build(settings, clock, tmp_path, server, then, accounts=accounts)
    handle(app, (ev_fn or event)(eid))
    return server, eid, only_run(conn)


# ---- common errors ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "then",
    ["- email.label: Newsletters", "- email.move: Recibos", "- email.archive: {}", "- digest.add: {}"],
)
def test_device_events_are_refused_without_touching_anything(settings, clock, tmp_path, conn, then):
    server, eid, r = run(settings, clock, tmp_path, conn, then, lambda i: event(i, device_id=1))
    assert r["status"] == "error" and action(r)["error"] == "email actions only run on server events"
    assert server.calls == []
    assert row(conn, eid)["archived_at"] is None and row(conn, eid)["digest_at"] is None
    assert row(conn, eid)["labels"] == "[]"


def test_missing_or_bad_email_id(settings, clock, tmp_path, conn):
    for data in ({}, {"email_id": "7"}, {"email_id": True}):
        server = FakeImapServer()
        app = build(settings, clock, tmp_path, server, "- digest.add: {}")
        handle(app, Event("email.received", EVENT_TS, None, data))
    errors = {action(r)["error"] for r in runs(conn)}
    assert errors == {"event has no email_id"}


def test_email_not_found(settings, clock, tmp_path, conn):
    app = build(settings, clock, tmp_path, FakeImapServer(), "- digest.add: {}")
    handle(app, event(4242))
    assert action(only_run(conn))["error"] == "email not found: 4242"


def test_feature_disabled_and_unknown_account(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    eid = add_row(conn, server)
    app = build(settings, clock, tmp_path, server, "- email.archive: {}", accounts=None)
    handle(app, event(eid))
    assert action(only_run(conn))["error"] == "email feature disabled"
    conn.execute("DELETE FROM rule_runs")
    eid2 = add_row(conn, server, account="ghost")
    app = build(settings, clock, tmp_path, server, "- email.archive: {}")
    handle(app, event(eid2))
    assert action(only_run(conn))["error"] == "unknown account: ghost"
    assert server.calls == []


# ---- email.label -----------------------------------------------------------------------------------


def test_label_on_gmail_adds_label_and_updates_row(settings, clock, tmp_path, conn):
    server, eid, r = run(settings, clock, tmp_path, conn, "- email.label: Newsletters")
    assert r["status"] == "ok", r["error"]
    assert action(r)["detail"] == {"email_id": eid, "label": "Newsletters"}
    (call,) = server.calls_named("store_gmail_labels")
    assert call[2:] == (("Newsletters",), ())
    assert json.loads(row(conn, eid)["labels"]) == ["Newsletters"]


def test_label_twice_keeps_one_entry_but_stores_again(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    eid = add_row(conn, server)
    app = build(settings, clock, tmp_path, server, "- email.label: Newsletters")
    handle(app, event(eid))
    handle(app, event(eid))
    assert len(server.calls_named("store_gmail_labels")) == 2
    assert json.loads(row(conn, eid)["labels"]) == ["Newsletters"]


def test_label_on_plain_imap_errors_without_connecting(settings, clock, tmp_path, conn):
    server, eid, r = run(settings, clock, tmp_path, conn, "- email.label: X", account="work")
    assert action(r)["error"] == "labels need a gmail account; use email.move"
    assert server.calls == []


def test_label_rendered_invalid_is_an_action_error(settings, clock, tmp_path, conn):
    server, _, r = run(
        settings, clock, tmp_path, conn, '- email.label: "{{ from_name }}"', lambda i: event(i, from_name="")
    )
    assert action(r)["error"] == "invalid label" and server.calls == []


def test_label_rendered_system_label_is_refused(settings, clock, tmp_path, conn):
    server, _, r = run(
        settings,
        clock,
        tmp_path,
        conn,
        '- email.label: "{{ from_name }}"',
        lambda i: event(i, from_name="[Gmail]/Trash"),
    )
    assert action(r)["error"] == "invalid label" and server.calls == []


# ---- email.move ------------------------------------------------------------------------------------


def test_move_moves_and_marks_row_and_second_run_is_skipped(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    server.add_folder("Recibos")
    eid = add_row(conn, server)
    app = build(settings, clock, tmp_path, server, "- email.move: Recibos")
    handle(app, event(eid))
    r = runs(conn)[0]
    assert r["status"] == "ok" and action(r)["detail"] == {"email_id": eid, "folder": "Recibos"}
    got = row(conn, eid)
    assert got["folder"] == "Recibos" and got["archived_at"] == iso_utc(clock())
    assert len(server.calls_named("move")) == 1
    handle(app, event(eid))
    detail = action(runs(conn)[1])["detail"]
    assert detail == {"email_id": eid, "folder": "Recibos", "skipped": "already archived"}
    assert len(server.calls_named("move")) == 1


def test_move_rendered_empty_folder_is_an_action_error(settings, clock, tmp_path, conn):
    server, _, r = run(
        settings, clock, tmp_path, conn, '- email.move: "{{ subject }}"', lambda i: event(i, subject="")
    )
    assert action(r)["error"] == "invalid folder" and server.calls == []


def test_move_rendered_forbidden_folder_has_no_imap_call(settings, clock, tmp_path, conn):
    server, _, r = run(
        settings,
        clock,
        tmp_path,
        conn,
        '- email.move: "{{ from_name }}"',
        lambda i: event(i, from_name="Papelera"),
    )
    assert action(r)["error"] == "invalid folder" and server.calls == []


def test_move_to_a_server_flagged_trash_folder_is_refused_without_move(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    server.add_folder("Limpieza", "\\Trash")
    eid = add_row(conn, server)
    app = build(settings, clock, tmp_path, server, "- email.move: Limpieza")
    handle(app, event(eid))
    r = only_run(conn)
    assert action(r)["error"] == "destination is a trash or spam folder: Limpieza"
    assert server.calls_named("move") == []
    assert row(conn, eid)["archived_at"] is None


def test_mailbox_error_becomes_action_error(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    eid = add_row(conn, server)
    app = build(settings, clock, tmp_path, server, "- email.move: Nada")
    handle(app, event(eid))
    assert action(only_run(conn))["error"] == "folder does not exist: Nada"
    assert row(conn, eid)["archived_at"] is None


def test_move_timeout_leaves_row_and_next_move_uses_a_new_session(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    server.add_folder("Recibos")
    first, second = add_row(conn, server), add_row(conn, server)
    reg = registry_with_actions()
    reg.replace_action("email.move", timeout_s=0.3)
    app = build(settings, clock, tmp_path, server, "- email.move: Recibos", registry=reg)
    server.hang_command("move")
    handle(app, event(first))
    err = action(runs(conn)[0])["error"]
    assert err.startswith("timeout after")
    assert row(conn, first)["archived_at"] is None
    handle(app, event(second))
    assert runs(conn)[1]["status"] == "ok" and row(conn, second)["folder"] == "Recibos"
    assert len(server.calls_named("connect")) == 2


# ---- email.archive ---------------------------------------------------------------------------------


def test_archive_on_gmail_removes_inbox_label_only(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    eid = add_row(conn, server)
    app = build(settings, clock, tmp_path, server, "- email.archive: {}")
    handle(app, event(eid))
    r = runs(conn)[0]
    assert action(r)["detail"] == {"email_id": eid, "folder": None}
    (call,) = server.calls_named("store_gmail_labels")
    assert call[2:] == ((), ("\\Inbox",)) and server.calls_named("move") == []
    got = row(conn, eid)
    assert got["archived_at"] == iso_utc(clock()) and got["folder"] is None
    handle(app, event(eid))
    assert action(runs(conn)[1])["detail"]["skipped"] == "already archived"
    assert len(server.calls_named("store_gmail_labels")) == 1


def test_archive_on_plain_imap_moves_to_archive_folder(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    server.add_folder("Archivo")
    eid = add_row(conn, server, account="work")
    app = build(settings, clock, tmp_path, server, "- email.archive: {}", accounts=IMAP_ACCOUNTS)
    handle(app, event(eid))
    r = only_run(conn)
    assert action(r)["detail"] == {"email_id": eid, "folder": "Archivo"}
    assert row(conn, eid)["folder"] == "Archivo" and row(conn, eid)["archived_at"] is not None
    handle(app, event(eid))
    assert action(runs(conn)[1])["detail"]["skipped"] == "already archived"


# ---- digest.add / digest.send / email.archived_summary ---------------------------------------------


def test_inbox_actions_touch_the_inbox_topic(settings, clock, tmp_path, conn, monkeypatch):
    server = FakeImapServer()
    eid = add_row(conn, server)
    app = build(settings, clock, tmp_path, server, "- digest.add: {}")
    touches = []
    monkeypatch.setattr(app.state.changes, "touch", lambda *t: touches.append(t))
    handle(app, event(eid))
    assert ("inbox",) in touches and ("runs",) in touches


def test_digest_add_twice_keeps_first_time(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    eid = add_row(conn, server)
    app = build(settings, clock, tmp_path, server, "- digest.add: {}")
    handle(app, event(eid))
    first = row(conn, eid)["digest_at"]
    clock.advance(minutes=5)
    handle(app, event(eid))
    details = [action(r)["detail"] for r in runs(conn)]
    assert details == [{"email_id": eid, "queued": True}, {"email_id": eid, "queued": False}]
    assert row(conn, eid)["digest_at"] == first and first is not None
    assert server.calls == []


def sched_event():
    return Event("schedule", EVENT_TS, None, {"rule_id": "r"})


def schedule_rule(settings, clock, tmp_path, server, then):
    path = tmp_path / "accounts.yml"
    path.write_text(ACCOUNTS, encoding="utf-8")
    s = dataclasses.replace(settings, email_accounts_path=path)
    s.rules_dir.mkdir(parents=True, exist_ok=True)
    (s.rules_dir / "r.yml").write_text(
        f'id: r\nwhen:\n  schedule:\n    cron: "0 19 * * *"\nthen:\n  - {then}\n', encoding="utf-8"
    )
    app = create_app(s, clock, registry_with_actions(), imap_connect=fake_connect(server))
    attach_email(app, path, server)
    app.state.rules.reload()
    return app


@respx.mock
def test_digest_send_posts_once_and_marks_rows(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    ids = [add_row(conn, server, digest_at="2026-12-09T06:30:00Z", subject=f"S{i}") for i in range(3)]
    other = add_row(conn, server)  # not queued
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = schedule_rule(settings, clock, tmp_path, server, "digest.send: {}")
    handle(app, sched_event())
    assert action(runs(conn)[0])["detail"] == {"count": 3, "sent": True}
    assert route.call_count == 1
    body = json.loads(route.calls[0].request.content)
    assert body["title"] == "Correo del día: 3 mensajes" and body["tags"] == ["incoming_envelope"]
    for i in ids:
        assert row(conn, i)["digested_at"] == iso_utc(clock())
    assert row(conn, other)["digested_at"] is None
    handle(app, sched_event())
    assert action(runs(conn)[1])["detail"] == {"count": 0, "sent": False}
    assert route.call_count == 1


@respx.mock
def test_digest_send_failure_keeps_rows_pending(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    eid = add_row(conn, server, digest_at="2026-12-09T06:30:00Z")
    respx.post(NTFY).mock(return_value=httpx.Response(500))
    app = schedule_rule(settings, clock, tmp_path, server, "digest.send: {}")
    handle(app, sched_event())
    assert only_run(conn)["status"] == "error"
    assert row(conn, eid)["digested_at"] is None


@respx.mock
def test_digest_send_runs_for_device_events_too(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    add_row(conn, server, digest_at="2026-12-09T06:30:00Z")
    respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = schedule_rule(settings, clock, tmp_path, server, "digest.send: {}")
    handle(app, Event("schedule", EVENT_TS, 1, {"rule_id": "r"}))
    assert action(only_run(conn))["detail"]["sent"] is True


@respx.mock
def test_archived_summary_window_and_low_priority(settings, clock, tmp_path, conn):
    server = FakeImapServer()
    now = clock()
    six = add_row(conn, server, archived_at=iso_utc(now - dt.timedelta(days=6)))
    add_row(conn, server, archived_at=iso_utc(now - dt.timedelta(days=8)))
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = schedule_rule(settings, clock, tmp_path, server, "email.archived_summary: {}")
    handle(app, sched_event())
    assert action(runs(conn)[0])["detail"] == {"count": 1, "sent": True}
    body = json.loads(route.calls[0].request.content)
    assert body["title"] == "Archivado esta semana: 1 correo" and body["priority"] == 2
    assert body["tags"] == ["file_folder"]
    assert row(conn, six)["digested_at"] is None  # nothing is marked


@respx.mock
def test_archived_summary_empty_posts_nothing(settings, clock, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = schedule_rule(settings, clock, tmp_path, FakeImapServer(), "email.archived_summary: {}")
    handle(app, sched_event())
    assert action(only_run(conn))["detail"] == {"count": 0, "sent": False}
    assert route.call_count == 0


# ---- the DB write after a successful IMAP change -----------------------------------------------------


def test_deadline_during_the_post_move_write_still_marks_the_row(
    settings, clock, tmp_path, conn, monkeypatch
):
    server = FakeImapServer()
    server.add_folder("Recibos")
    eid = add_row(conn, server)
    real = store.mark_archived

    def slow(*args, **kwargs):
        time.sleep(0.6)
        return real(*args, **kwargs)

    monkeypatch.setattr(store, "mark_archived", slow)
    reg = registry_with_actions()
    reg.replace_action("email.move", timeout_s=0.3)
    app = build(settings, clock, tmp_path, server, "- email.move: Recibos", registry=reg)

    async def go():
        await app.state.runner.handle_event(event(eid))
        await asyncio.sleep(1.0)  # the shielded write outlives the action deadline

    asyncio.run(go())
    assert action(only_run(conn))["error"].startswith("timeout after")
    assert len(server.calls_named("move")) == 1
    assert row(conn, eid)["archived_at"] is not None and row(conn, eid)["folder"] == "Recibos"


def test_failed_post_move_write_logs_an_error_with_email_and_destination(
    settings, clock, tmp_path, conn, monkeypatch, caplog
):
    server = FakeImapServer()
    server.add_folder("Recibos")
    eid = add_row(conn, server)

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(store, "mark_archived", boom)
    app = build(settings, clock, tmp_path, server, "- email.move: Recibos")
    with caplog.at_level(logging.ERROR, logger="app.mail.plugin"):
        handle(app, event(eid))
    assert only_run(conn)["status"] == "error"
    assert len(server.calls_named("move")) == 1
    assert row(conn, eid)["archived_at"] is None
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any(f"email {eid}" in m and "Recibos" in m for m in msgs), msgs


@respx.mock
def test_failed_digest_mark_logs_an_error_after_the_notification(
    settings, clock, tmp_path, conn, monkeypatch, caplog
):
    server = FakeImapServer()
    eid = add_row(conn, server, digest_at="2026-12-09T06:30:00Z")
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(store, "mark_digested", boom)
    app = schedule_rule(settings, clock, tmp_path, server, "digest.send: {}")
    with caplog.at_level(logging.ERROR, logger="app.mail.plugin"):
        handle(app, sched_event())
    assert route.call_count == 1 and row(conn, eid)["digested_at"] is None
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any("digest" in m and str(eid) in m for m in msgs), msgs


# ---- dry run ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "then",
    ["- email.label: Newsletters", "- email.move: Recibos", "- email.archive: {}", "- digest.add: {}"],
)
def test_dry_run_records_would_run_and_changes_nothing(settings, clock, tmp_path, conn, then):
    server = FakeImapServer()
    server.add_folder("Recibos")
    eid = add_row(conn, server)
    app = build(settings, clock, tmp_path, server, then, extra="dry_run: true\n")
    handle(app, event(eid))
    r = only_run(conn)
    assert r["status"] == "dry_run" and action(r)["status"] == "would_run"
    assert server.calls == []
    got = row(conn, eid)
    assert (got["archived_at"], got["digest_at"], got["labels"], got["folder"]) == (None, None, "[]", None)


# ---- load-time validation --------------------------------------------------------------------------


def load(then):
    reg = registry_with_actions()
    return parse_rule(rule_text("r", then=then), "r.yml", reg)


@pytest.mark.parametrize(
    "then",
    [
        "- email.move: INBOX",
        "- email.move: inbox",
        "- email.move: Trash",
        '- email.move: "INBOX.Junk"',
        '- email.move: "[Gmail]/Spam"',
        '- email.label: "[Gmail]/Trash"',
        "- email.label: Spam",
        "- email.label: trash",
        '- email.label: "INBOX/Junk/"',
        "- email.move: Trash/",
        "- email.move: Spam/",
        '- email.move: "INBOX.Trash."',
        '- email.label: "[google mail]/Important"',
        "- email.label: '\\Inbox'",
        '- email.label: ""',
        '- email.label: "a\\nb"',
        f'- email.label: "{"x" * 101}"',
        f'- email.move: "{"x" * 201}"',
        "- email.label: 5",
        "- email.move: {a: 1}",
        "- email.archive: {x: 1}",
        "- digest.add: {x: 1}",
        "- digest.send: {x: 1}",
        "- email.archived_summary: {x: 1}",
        "- email.archive: foo",
    ],
)
def test_load_time_validation_rejects(then):
    with pytest.raises(RuleError):
        load(then)


def test_load_time_accepts_valid_and_templates():
    for then in (
        "- email.label: Newsletters",
        "- email.move: Limpieza",
        '- email.move: "{{ subject }}"',
        '- email.label: "{{ from_name }}"',
        "- email.archive: {}",
        "- digest.add: {}",
    ):
        load(then)


def test_unknown_key_message():
    with pytest.raises(RuleError, match=r"unknown digest\.send key 'x'"):
        load("- digest.send: {x: 1}")


def test_registered_timeouts():
    reg = registry_with_actions()
    got = {n: reg.get_action(n).timeout_s for n in reg.actions if n.startswith(("email.", "digest."))}
    assert got == {
        "email.label": 60,
        "email.move": 60,
        "email.archive": 60,
        "digest.add": 10,
        "digest.send": 15,
        "email.archived_summary": 15,
        "email.from": 10,
    }


def test_accounts_file_with_forbidden_archive_folder_is_a_value_error(tmp_path):
    from app.mail.accounts import load_accounts

    path = tmp_path / "a.yml"
    path.write_text(IMAP_ACCOUNTS.replace("Archivo", "Trash"), encoding="utf-8")
    with pytest.raises(ValueError):
        load_accounts(path, explicit=True)


# ---- email.from (specs/phone-signals/prd4.md section 4) ----------------------------------------------


def from_event(**data):
    return Event("email.received", EVENT_TS, 1, data)  # a voice-style event: no email_id, any device


def from_app(settings, clock, tmp_path, then="- email.from: {quien: Ana}", **kw):
    return build(settings, clock, tmp_path, FakeImapServer(), then, **kw)


def test_email_from_validation_and_timeout():
    reg = registry_with_actions()
    assert reg.get_action("email.from").timeout_s == 10

    def parse(then):
        return parse_rule(f"id: t\nwhen: email.received\nthen:\n  - {then}\n", "t.yml", reg)

    parse("email.from: {quien: Ana}")
    parse('email.from: {quien: "{{ who }}"}')
    for bad in (
        "email.from: {}",
        "email.from: {quien: 3}",
        "email.from: Ana",
        "email.from: {quien: a, x: 1}",
    ):
        with pytest.raises(RuleError):
            parse(bad)


@respx.mock
def test_email_from_lists_matches_newest_first_and_excludes_old_and_duplicates(
    settings, clock, tmp_path, conn
):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    server = FakeImapServer()
    now = clock()
    ago = lambda d, h=0: iso_utc(now - dt.timedelta(days=d, hours=h))  # noqa: E731
    add_row(conn, server, from_name="Ana López", subject="Presupuesto Q1", level="vip", received_at=ago(1))
    add_row(conn, server, from_name="Anabel", from_addr="b@x.com", subject="Fotos", received_at=ago(2))
    add_row(conn, server, from_name="", from_addr="ana@x.com", subject="Re: acta", received_at=ago(3))
    first = add_row(conn, server, from_name="Ana Vieja", received_at=ago(15))
    add_row(conn, server, from_name="Ana Dup", received_at=ago(1), duplicate_of=first)
    add_row(conn, server, from_name="Luis", received_at=ago(1))
    app = from_app(settings, clock, tmp_path)
    attach_email(app, tmp_path / "accounts.yml", server)
    handle(app, from_event())
    r = only_run(conn)
    assert r["status"] == "ok", r["error"]
    assert action(r)["detail"] == {"matches": 3, "shown": 3}
    body = json.loads(route.calls[0].request.content)
    assert body["title"] == "Correos de «Ana» (3)" and body["tags"] == ["incoming_envelope"]
    lines = body["message"].split("\n")
    assert lines[0].startswith("★ ") and "Ana López — Presupuesto Q1" in lines[0]
    assert "Anabel — Fotos" in lines[1] and "ana@x.com — Re: acta" in lines[2]
    assert server.calls == []


@respx.mock
def test_email_from_accent_insensitive_and_templated(settings, clock, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    add_row(conn, FakeImapServer(), from_name="Pepe Martínez", received_at=iso_utc(clock()))
    app = from_app(settings, clock, tmp_path, '- email.from: {quien: "{{ who }}"}')
    handle(app, from_event(who="MARTINEZ"))
    assert action(only_run(conn))["detail"] == {"matches": 1, "shown": 1}
    assert json.loads(route.calls[0].request.content)["title"] == "Correos de «MARTINEZ» (1)"


@respx.mock
def test_email_from_more_than_five_and_nothing(settings, clock, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    server = FakeImapServer()
    for i in range(7):
        add_row(conn, server, from_name="Ana", received_at=iso_utc(clock() - dt.timedelta(hours=i)))
    app = from_app(settings, clock, tmp_path)
    handle(app, from_event())
    assert action(runs(conn)[0])["detail"] == {"matches": 7, "shown": 5}
    assert json.loads(route.calls[0].request.content)["message"].endswith("+2 más")
    app = from_app(settings, clock, tmp_path, "- email.from: {quien: zzz}")
    handle(app, from_event())
    assert action(runs(conn)[1])["detail"] == {"matches": 0, "shown": 0}
    body = json.loads(route.calls[1].request.content)
    assert (body["title"], body["message"]) == ("Correo", "No hay correos de «zzz» en los últimos 14 días.")


@respx.mock
def test_email_from_matches_off_the_event_loop_thread(settings, clock, tmp_path, conn, monkeypatch):
    respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    add_row(conn, FakeImapServer(), from_name="Ana", received_at=iso_utc(clock()))
    seen = []
    real = lookup.match_sender

    def spy(rows, needle):
        seen.append(threading.current_thread())
        return real(rows, needle)

    monkeypatch.setattr(lookup, "match_sender", spy)
    handle(from_app(settings, clock, tmp_path), from_event())
    assert len(seen) == 1 and seen[0] is not threading.main_thread()


@respx.mock
def test_email_from_empty_sender_notifies_then_fails(settings, clock, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = from_app(settings, clock, tmp_path, '- email.from: {quien: "{{ who }}"}')
    handle(app, from_event(who="  "))
    r = only_run(conn)
    assert r["status"] == "error" and action(r)["error"] == "empty sender"
    assert json.loads(route.calls[0].request.content)["message"] == (
        "¿De quién? Di, por ejemplo, «correos de Ana»."
    )


@respx.mock
def test_email_from_disabled(settings, clock, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = from_app(settings, clock, tmp_path, accounts=None)
    handle(app, from_event())
    r = only_run(conn)
    assert r["status"] == "error" and action(r)["error"] == "email disabled"
    assert route.call_count == 0
