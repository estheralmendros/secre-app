"""Shipped email rules end to end: fake IMAP + respx + the real runner and scheduler
(specs/email-triage/prd3.md section 6)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import time
from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient

from app import db
from app.mail.service import EmailTimings
from app.main import create_app
from app.rules.loader import RESERVED_FILES
from tests.conftest import DEFAULT_NOW, LOGIN
from tests.fake_imap import FakeImapServer, fake_connect, make_message

NTFY = "http://127.0.0.1:8002"
EXAMPLES = Path(__file__).resolve().parents[2] / "rules.example"
ACCOUNTS = """\
accounts:
  - name: personal
    provider: gmail
    host: imap.gmail.com
    user: yo@gmail.com
    password: "pw-personal"
"""
EMAIL_RULES = ("correo-vip", "correo-resumen-anadir", "correo-newsletters", "correo-silenciados")
FINAL = ("dry_run", "ok")


def until(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, "condition not reached in time"
        time.sleep(0.01)


def run_status(conn, rule):
    return [
        r["status"] for r in conn.execute("SELECT status FROM rule_runs WHERE rule=? ORDER BY id", (rule,))
    ]


def finished(conn, rule):
    return any(st in FINAL for st in run_status(conn, rule))


def action_entries(conn, rule):
    out = []
    for r in conn.execute("SELECT result FROM rule_runs WHERE rule=? ORDER BY id", (rule,)):
        out += json.loads(r["result"])["actions"] if r["result"] else []
    return out


def newsletter():
    header, text = make_message(from_addr="ofertas@shop.example", from_name="Tienda", subject="Ofertas")
    header = header.replace(b"MIME-Version", b"List-Unsubscribe: <mailto:u@shop.example>\r\nMIME-Version")
    return header, text


def scenario(settings, clock, tmp_path, *, live):
    """Start the app with the shipped rules, deliver four mails, fire both schedules.

    Returns ``(server, conn, ntfy_route)`` after everything has run (the app is stopped)."""
    path = tmp_path / "accounts.yml"
    path.write_text(ACCOUNTS, encoding="utf-8")
    s = dataclasses.replace(settings, email_accounts_path=path)
    s.rules_dir.mkdir(parents=True, exist_ok=True)
    for f in EXAMPLES.glob("*.yml"):
        if f.name in RESERVED_FILES or f.name.startswith("contexto-"):
            continue  # side files are seeded by the app; the context rules would change the mode
        text = f.read_text(encoding="utf-8")
        if live:
            assert text.count("dry_run: true") == 1, f.name
            text = text.replace("dry_run: true", "dry_run: false")
        (s.rules_dir / f.name).write_text(text, encoding="utf-8")
    server = FakeImapServer()
    app = create_app(s, clock=clock, imap_connect=fake_connect(server, command_timeout_s=1.0))
    app.state.email_timings = EmailTimings(idle_refresh_s=0.2, backoff_initial_s=0.01, backoff_max_s=0.05)
    conn = db.connect(s.db_path)
    with respx.mock:
        route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
        with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}):
            with db.transaction(conn):
                conn.executemany(
                    "INSERT INTO lists(name, value) VALUES (?, ?)",
                    [("vip", "ana@example.com"), ("muted", "spam.example")],
                )
            service = app.state.services["email"]
            until(lambda: all(st.state == "connected" for st in service.statuses()))
            server.deliver(
                *make_message(message_id="<vip@x>", subject="Reunion", from_addr="ana@example.com")
            )
            server.deliver(*make_message(message_id="<n@x>", subject="Factura", from_addr="bob@example.com"))
            server.deliver(*newsletter())
            server.deliver(*make_message(message_id="<m@x>", subject="Gana", from_addr="x@spam.example"))
            until(lambda: all(finished(conn, r) for r in EMAIL_RULES))
            until(lambda: conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0] == 4)
            for rule in ("correo-resumen-diario", "correo-resumen-archivados"):
                fut = asyncio.run_coroutine_threadsafe(
                    app.state.scheduler.fire_rule(rule, DEFAULT_NOW), app.state.loop
                )
                fut.result(5)
                until(lambda rule=rule: finished(conn, rule))
    return server, conn, route


def posts(route):
    return [json.loads(c.request.content) for c in route.calls]


def test_live_rules_notify_queue_label_archive_and_summarise(settings, clock, tmp_path):
    server, conn, route = scenario(settings, clock, tmp_path, live=True)
    try:
        by_subject = {r["subject"]: dict(r) for r in conn.execute("SELECT * FROM emails")}
        assert {k: v["level"] for k, v in by_subject.items()} == {
            "Reunion": "vip",
            "Factura": "normal",
            "Ofertas": "noise",
            "Gana": "noise",
        }
        sent = posts(route)
        vip = [p for p in sent if p["title"].startswith("Correo VIP")]
        assert len(vip) == 1 and vip[0]["priority"] == 4  # ntfy "high"
        digest = [p for p in sent if p["title"].startswith("Correo del día")]
        assert (
            len(digest) == 1 and "Factura" in digest[0]["message"] and "Reunion" not in digest[0]["message"]
        )
        summary = [p for p in sent if p["title"].startswith("Archivado esta semana")]
        assert (
            len(summary) == 1 and "Gana" in summary[0]["message"] and "Factura" not in summary[0]["message"]
        )
        assert len(sent) == 3
        assert by_subject["Factura"]["digest_at"] and by_subject["Factura"]["digested_at"]
        assert by_subject["Reunion"]["digest_at"] is None
        assert json.loads(by_subject["Ofertas"]["labels"]) == ["Newsletters"]
        assert by_subject["Gana"]["archived_at"] and by_subject["Ofertas"]["archived_at"] is None
        # exact calls (name, uid, add, remove), any order: label the newsletter, remove \\Inbox for muted
        store = [c for c in server.calls if c[0] == "store_gmail_labels"]
        assert sorted(store) == sorted(
            [
                ("store_gmail_labels", by_subject["Ofertas"]["uid"], ("Newsletters",), ()),
                ("store_gmail_labels", by_subject["Gana"]["uid"], (), ("\\Inbox",)),
            ]
        )
        for rule in ("correo-vip", "correo-resumen-diario", "correo-resumen-archivados"):
            assert "ok" in run_status(conn, rule), rule
        assert not [r for r in conn.execute("SELECT rule FROM rule_runs WHERE status='error'")]
    finally:
        conn.close()


def test_shipped_dry_run_rules_write_nothing(settings, clock, tmp_path):
    server, conn, route = scenario(settings, clock, tmp_path, live=False)
    try:
        assert route.call_count == 0
        assert not [c for c in server.calls if c[0] in ("store_gmail_labels", "move")]
        for rule in (*EMAIL_RULES, "correo-resumen-diario", "correo-resumen-archivados"):
            assert "dry_run" in run_status(conn, rule)
            entries = action_entries(conn, rule)
            assert entries and {e["status"] for e in entries} == {"would_run"}, rule
        row = conn.execute(
            "SELECT COUNT(*) FROM emails WHERE digest_at IS NOT NULL OR archived_at IS NOT NULL "
            "OR labels != '[]'"
        ).fetchone()[0]
        assert row == 0
    finally:
        conn.close()
