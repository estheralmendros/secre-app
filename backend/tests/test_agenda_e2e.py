"""Shipped calendar rules end to end: respx for Google and ntfy, real runner and scheduler
(specs/calendar/prd3.md section 7)."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import json
import time
from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from tests.agenda_fixtures import google_item, respx_google, write_config
from tests.conftest import LOGIN, FakeClock
from tests.test_agenda_starting import insert_email

NTFY = "http://127.0.0.1:8002"
EXAMPLES = Path(__file__).resolve().parents[2] / "rules.example"
RULES = ("calendario-reunion", "calendario-resumen-manana")
START = dt.datetime(2026, 12, 14, 9, 40, tzinfo=dt.UTC)  # Monday 10:40 Madrid
TICK = dt.datetime(2026, 12, 14, 9, 50, tzinfo=dt.UTC)  # 10:50 Madrid: the 11:00 meeting is 10 min away


def until(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, "condition not reached in time"
        time.sleep(0.01)


def statuses(conn, rule):
    return [
        r["status"] for r in conn.execute("SELECT status FROM rule_runs WHERE rule=? ORDER BY id", (rule,))
    ]


def scenario(settings, tmp_path, *, live):
    """Start the app with the two shipped calendar rules, sync, tick at 10:50 and fire the summary."""
    clock = FakeClock(START)
    path = write_config(tmp_path / "calendar.yml", working_hours={"mon": "09:00-18:00"})
    s = dataclasses.replace(settings, calendar_config_path=path, calendar_config_explicit=True)
    s.rules_dir.mkdir(parents=True, exist_ok=True)
    for name in RULES:
        text = (EXAMPLES / f"{name}.yml").read_text(encoding="utf-8")
        if live:
            assert text.count("dry_run: true") == 1, name
            text = text.replace("dry_run: true", "dry_run: false")
        (s.rules_dir / f"{name}.yml").write_text(text, encoding="utf-8")
    app = create_app(s, clock=clock)
    conn = db.connect(s.db_path)
    item = google_item(
        id="m1",
        summary="Revisión trimestral",
        location="Sala 2",
        start={"dateTime": "2026-12-14T11:00:00+01:00", "timeZone": "Europe/Madrid"},
        end={"dateTime": "2026-12-14T12:00:00+01:00", "timeZone": "Europe/Madrid"},
        organizer={"email": "ana@example.com"},
        attendees=[{"email": "ana@example.com", "responseStatus": "accepted"}],
    )
    with respx.mock:
        respx_google(respx.mock, [[item]])
        route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
        with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}):
            service = app.state.services["calendar"]
            until(lambda: service.status().last_success_at is not None)
            with db.transaction(conn):
                insert_email(
                    conn, "ana@example.com", "Re: Revisión trimestral: cifras", "2026-12-13T17:02:11Z"
                )
            clock.now = TICK
            loop = app.state.loop
            asyncio.run_coroutine_threadsafe(service.tick(TICK), loop).result(5)
            until(
                lambda: len(statuses(conn, "calendario-reunion")) > 0
                and statuses(conn, "calendario-reunion")[-1] != "running"
            )
            asyncio.run_coroutine_threadsafe(
                app.state.scheduler.fire_rule("calendario-resumen-manana", TICK), loop
            ).result(5)
            until(
                lambda: len(statuses(conn, "calendario-resumen-manana")) > 0
                and statuses(conn, "calendario-resumen-manana")[-1] != "running"
            )
    return conn, route


def posts(route):
    return [json.loads(c.request.content) for c in route.calls]


def test_live_rules_post_the_meeting_alert_and_the_summary(settings, tmp_path):
    conn, route = scenario(settings, tmp_path, live=True)
    try:
        assert statuses(conn, "calendario-reunion") == ["ok"]
        assert statuses(conn, "calendario-resumen-manana") == ["ok"]
        by_title = {p["title"]: p for p in posts(route)}
        assert len(route.calls) == 2
        alert = by_title["Reunión en 10 min: Revisión trimestral"]
        assert alert["priority"] == 4  # NtfyClient sends PRIORITIES["high"]
        assert alert["message"].splitlines() == [
            "11:00-12:00 · Sala 2",
            "✉ Ana — Re: Revisión trimestral: cifras",
        ]
        summary = next(p for t, p in by_title.items() if not t.startswith("Reunión en"))
        assert summary["message"].splitlines() == [
            "Reuniones (1):",
            "11:00-12:00 Revisión trimestral · Sala 2",
            "Huecos libres (30 min o más): 12:00-18:00",
        ]
    finally:
        conn.close()


def test_shipped_dry_run_posts_nothing_and_records_would_run(settings, tmp_path):
    conn, route = scenario(settings, tmp_path, live=False)
    try:
        assert route.calls.call_count == 0
        for rule in RULES:
            assert statuses(conn, rule) == ["dry_run"]
            row = conn.execute("SELECT result FROM rule_runs WHERE rule=?", (rule,)).fetchone()
            actions = json.loads(row["result"])["actions"]
            assert actions and all(a["status"] == "would_run" for a in actions)
    finally:
        conn.close()
