"""Shipped commands.yml end to end: seeded events and emails, paired client, POST /api/v1/voice
(specs/phone-signals/prd4.md, Testing Decisions)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import shutil
import time
from pathlib import Path

import respx
from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from tests.agenda_fixtures import google_item, respx_google, write_config
from tests.conftest import LOGIN, FakeClock, pair_device
from tests.fake_imap import FakeImapServer, fake_connect
from tests.test_agenda_starting import insert_email

EXAMPLES = Path(__file__).resolve().parents[2] / "rules.example"
ACCOUNTS = (
    "accounts:\n  - name: personal\n    provider: gmail\n    host: imap.gmail.com\n"
    '    user: yo@gmail.com\n    password: "pw-personal"\n'
)
START = dt.datetime(2026, 12, 14, 9, 40, tzinfo=dt.UTC)  # Monday 10:40 Madrid


def until(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, "condition not reached in time"
        time.sleep(0.01)


def say(client, text):
    r = client.post("/api/v1/voice", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def test_shipped_commands_answer_over_the_voice_endpoint(settings, tmp_path):
    clock = FakeClock(START)
    path = write_config(tmp_path / "calendar.yml", working_hours={"tue": "09:00-18:00"})
    accounts = tmp_path / "accounts.yml"
    accounts.write_text(ACCOUNTS, encoding="utf-8")
    s = dataclasses.replace(
        settings, calendar_config_path=path, calendar_config_explicit=True, email_accounts_path=accounts
    )
    s.rules_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(EXAMPLES / "commands.yml", s.rules_dir / "commands.yml")
    shutil.copy(EXAMPLES / "context.yml", s.rules_dir / "context.yml")
    app = create_app(s, clock=clock, imap_connect=fake_connect(FakeImapServer(), command_timeout_s=1.0))
    conn = db.connect(s.db_path)
    item = google_item(
        id="m1",
        summary="Revisión trimestral",
        location="Sala 2",
        start={"dateTime": "2026-12-15T11:00:00+01:00", "timeZone": "Europe/Madrid"},
        end={"dateTime": "2026-12-15T12:00:00+01:00", "timeZone": "Europe/Madrid"},
    )
    try:
        with respx.mock:
            respx_google(respx.mock, [[item]])
            with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
                service = app.state.services["calendar"]
                until(lambda: service.status().last_success_at is not None)
                with db.transaction(conn):
                    insert_email(conn, "ana@example.com", "Cifras del trimestre", "2026-12-13T17:02:11Z")
                _, token = pair_device(c, conn, clock)
                c.headers["Authorization"] = f"Bearer {token}"

                body = say(c, "qué tengo mañana")
                assert body["matched"] and body["command"] == "que-tengo" and body["status"] == "ok"
                assert body["answer"]["title"] == "Agenda del martes 15 de diciembre"
                assert "11:00-12:00 Revisión trimestral · Sala 2" in body["answer"]["body"]

                body = say(c, "correos de Ana")
                assert body["command"] == "correos-de" and body["status"] == "ok"
                assert "Cifras del trimestre" in body["answer"]["body"]

                body = say(c, "modo no molestar hasta las 8")
                assert body["command"] == "modo" and body["status"] == "ok"
                state = c.get("/api/v1/context").json()
                assert state["mode"]["value"] == "no-molestar"
                assert state["mode"]["override"]["value"] == "no-molestar"
                assert (
                    state["mode"]["override"]["until"] == "2026-12-14T19:00:00Z"
                )  # 20:00 Madrid: the next "8" is 8 pm, 9 h 20 min ahead (not capped)

                body = say(c, "modo automático")
                assert body["command"] == "modo-automatico" and body["status"] == "ok"
                state = c.get("/api/v1/context").json()
                assert state["mode"]["override"] is None
                assert state["mode"]["value"] != "no-molestar"  # no automatic mode is set in this scenario
    finally:
        conn.close()
