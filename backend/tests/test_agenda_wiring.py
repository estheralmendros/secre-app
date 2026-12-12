"""Calendar lifespan wiring (specs/calendar/prd2.md section 6)."""

from __future__ import annotations

import asyncio
import dataclasses
import threading
import time

import httpx
from fastapi.testclient import TestClient

from app import db
from app.agenda.service import CalendarService
from app.main import create_app
from tests.agenda_fixtures import ACCESS_TOKEN, google_item, write_config
from tests.conftest import LOGIN


def calendar_hooks(app):
    return [h for h in app.state.ruleset_hooks if isinstance(getattr(h, "__self__", None), CalendarService)]


def enabled_settings(settings, tmp_path):
    path = write_config(tmp_path / "calendar.yml")
    return dataclasses.replace(settings, calendar_config_path=path, calendar_config_explicit=True)


def make_client(app):
    return TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN})


def test_disabled_without_calendar_file(app, client):
    assert client.get("/api/health").status_code == 200
    service = app.state.services["calendar"]
    assert service.enabled is False


def test_two_lifespan_cycles_leave_one_hook(settings, clock, tmp_path):
    transport = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"access_token": ACCESS_TOKEN, "expires_in": 3600, "items": []})
    )
    app = create_app(enabled_settings(settings, tmp_path), clock=clock, calendar_transport=transport)
    for _ in range(2):
        with make_client(app) as c:
            assert c.get("/api/health").status_code == 200
            assert len(calendar_hooks(app)) == 1
        assert calendar_hooks(app) == []


def test_startup_returns_before_a_slow_google_answers(settings, clock, tmp_path):
    gate = threading.Event()
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": ACCESS_TOKEN, "expires_in": 3600})
        seen.append(1)
        while not gate.is_set():
            await asyncio.sleep(0.01)
        return httpx.Response(200, json={"items": [google_item(id="e1")]})

    app = create_app(
        enabled_settings(settings, tmp_path), clock=clock, calendar_transport=httpx.MockTransport(handler)
    )
    with make_client(app) as c:  # startup returned although Google is still gated
        assert c.get("/api/health").status_code == 200
        deadline = time.monotonic() + 5
        while not seen and time.monotonic() < deadline:
            time.sleep(0.01)
        assert seen
        service = app.state.services["calendar"]
        assert service.enabled
        gate.set()
        deadline = time.monotonic() + 5
        while service.status().last_success_at is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert service.status().calendars[0].event_count == 1
    conn = db.connect(settings.db_path)
    try:
        assert conn.execute("SELECT google_id FROM events").fetchall()[0][0] == "e1"
    finally:
        conn.close()
