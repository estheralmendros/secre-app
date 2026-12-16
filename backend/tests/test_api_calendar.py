"""GET /api/v1/calendar/{today,free-slots,status} (specs/calendar/prd3.md section 6)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import sys

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from tests.agenda_fixtures import CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN, write_config
from tests.agenda_runtime import insert_event
from tests.conftest import LOGIN, FakeClock, pair_device

NOW = dt.datetime(2026, 12, 14, 8, 0, tzinfo=dt.UTC)  # Monday 09:00 Madrid
HOURS = {"mon": "09:00-14:00, 15:00-18:00", "tue": "09:00-15:00"}


@pytest.fixture
def cal(settings, tmp_path):
    """Paired client of an app with the calendar enabled, plus a DB connection."""
    clock = FakeClock(NOW)
    path = write_config(tmp_path / "calendar.yml", working_hours=HOURS, min_free_minutes=30)
    s = dataclasses.replace(settings, calendar_config_path=path, calendar_config_explicit=True)
    app = create_app(s, clock=clock)
    conn = db.connect(s.db_path)
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        _, token = pair_device(c, conn, clock)
        c.headers["Authorization"] = f"Bearer {token}"
        yield c, conn
    conn.close()


@pytest.fixture
def cal_midnight(settings, tmp_path):
    clock = FakeClock(NOW)
    path = write_config(tmp_path / "calendar.yml", working_hours={"mon": "09:00-24:00"}, min_free_minutes=30)
    s = dataclasses.replace(settings, calendar_config_path=path, calendar_config_explicit=True)
    app = create_app(s, clock=clock)
    conn = db.connect(s.db_path)
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        _, token = pair_device(c, conn, clock)
        c.headers["Authorization"] = f"Bearer {token}"
        yield c
    conn.close()


def test_slot_ending_at_midnight_shows_24_00(cal_midnight):
    for path in ("today", "free-slots"):
        body = cal_midnight.get(f"/api/v1/calendar/{path}").json()
        assert body["working_hours"] == ["09:00-24:00"]
        assert body["free_slots"][-1]["end_local"] == "24:00"


def seed(conn, *args, **kw):
    with db.transaction(conn):
        insert_event(conn, *args, **kw)


def test_today_shape(cal):
    c, conn = cal
    seed(
        conn,
        "a1",
        "2026-12-14T10:00:00Z",
        "2026-12-14T11:00:00Z",
        title="Revision",
        location="Sala 2",
        attendees='["ana@example.com"]',
        organizer="ana@example.com",
        html_link="https://x/e",
    )
    seed(
        conn,
        "h1",
        "2026-12-13T23:00:00Z",
        "2026-12-14T23:00:00Z",
        title="Vacaciones",
        all_day=1,
        start_date="2026-12-14",
        end_date="2026-12-19",
    )
    r = c.get("/api/v1/calendar/today")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["date"] == "2026-12-14" and body["timezone"] == "Europe/Madrid"
    assert body["events"] == [
        {
            "event_id": "a1",
            "calendar_id": "primary",
            "title": "Revision",
            "start": "2026-12-14T10:00:00Z",
            "end": "2026-12-14T11:00:00Z",
            "start_local": "11:00",
            "end_local": "12:00",
            "location": "Sala 2",
            "attendees": ["ana@example.com"],
            "organizer": "ana@example.com",
            "html_link": "https://x/e",
            "transparent": False,
        }
    ]
    assert body["all_day"] == [
        {
            "event_id": "h1",
            "calendar_id": "primary",
            "title": "Vacaciones",
            "start_date": "2026-12-14",
            "end_date": "2026-12-19",
        }
    ]
    assert body["working_hours"] == ["09:00-14:00", "15:00-18:00"]
    assert body["min_free_minutes"] == 30
    # clipped to now (09:00 Madrid); busy 11:00-12:00
    assert [(s["start_local"], s["end_local"], s["minutes"]) for s in body["free_slots"]] == [
        ("09:00", "11:00", 120),
        ("12:00", "14:00", 120),
        ("15:00", "18:00", 180),
    ]
    assert body["free_slots"][0]["start"] == "2026-12-14T08:00:00Z"
    assert body["sync"].keys() == {"last_success_at", "last_error"}


def test_transparent_event_listed_but_does_not_split(cal):
    c, conn = cal
    seed(conn, "t1", "2026-12-14T10:00:00Z", "2026-12-14T11:00:00Z", transparent=1)
    body = c.get("/api/v1/calendar/today").json()
    assert body["events"][0]["transparent"] is True
    assert body["free_slots"][0]["end_local"] == "14:00"


def test_non_working_day_has_no_hours_or_slots(cal, clock):
    c, _ = cal
    r = c.get("/api/v1/calendar/free-slots", params={"date": "2026-12-19"})  # Saturday
    assert r.status_code == 200
    assert r.json()["working_hours"] == [] and r.json()["free_slots"] == []


def test_free_slots_other_day_not_clipped_and_default_min(cal):
    c, conn = cal
    seed(conn, "b", "2026-12-15T08:00:00Z", "2026-12-15T09:00:00Z")  # 09:00-10:00 Madrid
    r = c.get("/api/v1/calendar/free-slots", params={"date": "2026-12-15"})
    body = r.json()
    assert body["date"] == "2026-12-15" and body["min_minutes"] == 30
    assert body["working_hours"] == ["09:00-15:00"]
    assert [(s["start_local"], s["end_local"]) for s in body["free_slots"]] == [("10:00", "15:00")]
    r = c.get("/api/v1/calendar/free-slots", params={"date": "2026-12-15", "min_minutes": 360})
    assert r.json()["free_slots"] == [] and r.json()["min_minutes"] == 360


def test_free_slots_default_date_is_today(cal):
    c, _ = cal
    assert c.get("/api/v1/calendar/free-slots").json()["date"] == "2026-12-14"


def test_free_slots_date_bounds(cal):
    c, _ = cal
    assert c.get("/api/v1/calendar/free-slots", params={"date": "2027-01-12"}).status_code == 200
    for bad in ("2027-01-13", "2026-12-13"):
        r = c.get("/api/v1/calendar/free-slots", params={"date": bad})
        assert r.status_code == 422
        err = r.json()["error"]
        assert err["code"] == "VALIDATION_ERROR"
        assert err["message"] == "La fecha debe estar entre 2026-12-14 y 2027-01-12."
        assert "date" in err["details"]["fields"]


@pytest.mark.parametrize("params", [{"date": "2026-13-01"}, {"min_minutes": 4}, {"min_minutes": 481}])
def test_free_slots_invalid_params(cal, params):
    c, _ = cal
    r = c.get("/api/v1/calendar/free-slots", params=params)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_status_enabled_has_no_secrets(cal):
    c, _ = cal
    r = c.get("/api/v1/calendar/status")
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is True and body["sync_minutes"] == 10
    assert body["calendars"][0]["id"] == "primary"
    assert set(body) == {
        "enabled",
        "sync_minutes",
        "last_sync_at",
        "last_success_at",
        "last_error",
        "error_kind",
        "consecutive_failures",
        "calendars",
    }
    for secret in (CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN):
        assert secret not in r.text


def test_disabled(paired_client):
    for path in ("/api/v1/calendar/today", "/api/v1/calendar/free-slots", "/api/v1/calendar/next"):
        r = paired_client.get(path)
        assert r.status_code == 409
        assert r.json() == {
            "error": {
                "code": "CALENDAR_DISABLED",
                "message": "El calendario no está configurado (ver /etc/assistant/calendar.yml).",
                "details": {},
            }
        }
    assert paired_client.get("/api/v1/calendar/status").json() == {
        "enabled": False,
        "sync_minutes": None,
        "last_sync_at": None,
        "last_success_at": None,
        "last_error": None,
        "error_kind": None,
        "consecutive_failures": 0,
        "calendars": [],
    }


def test_disabled_answers_before_taking_a_pooled_connection(paired_client, app, monkeypatch):
    real = app.state.pool.connection

    def spy(*a, **k):
        if sys._getframe(1).f_code.co_name == "get_conn":  # the guard's own lookup is fine
            raise AssertionError("no pooled connection expected")
        return real(*a, **k)

    monkeypatch.setattr(app.state.pool, "connection", spy)
    for path in ("today", "free-slots"):
        assert paired_client.get(f"/api/v1/calendar/{path}").status_code == 409


def test_status_without_service(paired_client, app):
    app.state.services.pop("calendar", None)
    assert paired_client.get("/api/v1/calendar/status").json()["enabled"] is False


# ---- GET /next -------------------------------------------------------------------------------------


def seed_mail(conn, email_id, addr, subject, received):
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO emails (id, account, uidvalidity, uid, from_addr, from_name, subject, level,"
            " reason, received_at, ingested_at) VALUES (?, 'casa', 1, ?, ?, 'Ana Ruiz', ?, 'normal',"
            " 'default', ?, ?)",
            (email_id, email_id, addr, subject, received, received),
        )


def test_next_returns_the_next_event_today_with_related_mail(cal):
    c, conn = cal
    seed(conn, "later", "2026-12-14T15:00:00Z", "2026-12-14T16:00:00Z", title="Tarde")
    seed(
        conn,
        "a1",
        "2026-12-14T08:25:00Z",
        "2026-12-14T09:25:00Z",
        title="Revision trimestral",
        location="Sala 2",
        attendees='["ana@ruiz.es", "luis@x.es"]',
        organizer="marta@x.es",
        html_link="https://x/e",
    )
    seed_mail(conn, 812, "ana@ruiz.es", "Cifras para la revision", "2026-12-13T17:02:00Z")
    r = c.get("/api/v1/calendar/next")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["event"] == {
        "event_id": "a1",
        "calendar_id": "primary",
        "title": "Revision trimestral",
        "start": "2026-12-14T08:25:00Z",
        "end": "2026-12-14T09:25:00Z",
        "start_local": "09:25",
        "end_local": "10:25",
        "location": "Sala 2",
        "attendees": ["ana@ruiz.es", "luis@x.es"],
        "organizer": "marta@x.es",
        "html_link": "https://x/e",
        "starts_in_minutes": 25,
    }
    assert body["related"] == [
        {
            "id": 812,
            "from_name": "Ana Ruiz",
            "from_addr": "ana@ruiz.es",
            "subject": "Cifras para la revision",
            "received_at": "2026-12-13T17:02:00Z",
        }
    ]
    assert body["sync"].keys() == {"last_success_at", "last_error"}


def test_next_floors_the_minutes_until_start(cal):
    c, conn = cal
    seed(conn, "a1", "2026-12-14T08:00:59Z", "2026-12-14T09:00:00Z")
    assert c.get("/api/v1/calendar/next").json()["event"]["starts_in_minutes"] == 0


def test_next_skips_in_progress_transparent_all_day_and_tomorrow(cal):
    c, conn = cal
    seed(conn, "running", "2026-12-14T07:30:00Z", "2026-12-14T09:00:00Z")
    seed(conn, "free", "2026-12-14T09:00:00Z", "2026-12-14T10:00:00Z", transparent=1)
    seed(
        conn, "day", "2026-12-13T23:00:00Z", "2026-12-14T23:00:00Z", all_day=1,
        start_date="2026-12-14", end_date="2026-12-15",
    )  # fmt: skip
    seed(conn, "tomorrow", "2026-12-14T23:00:00Z", "2026-12-15T00:00:00Z")  # Madrid midnight of the 15th
    assert c.get("/api/v1/calendar/next").json() == {
        "event": None,
        "related": [],
        "sync": {"last_success_at": None, "last_error": None},
    }
    seed(conn, "ok", "2026-12-14T12:00:00Z", "2026-12-14T13:00:00Z")
    assert c.get("/api/v1/calendar/next").json()["event"]["event_id"] == "ok"
