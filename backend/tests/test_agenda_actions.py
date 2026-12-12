"""calendar.summary action (specs/calendar/prd3.md section 4): through the runner, ntfy via respx."""

from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import httpx
import pytest
import respx

from app.bus import Event
from app.rules.model import RuleError, parse_rule
from tests.agenda_runtime import insert_event, make_app
from tests.conftest import FakeClock
from tests.rules_helpers import registry_with_actions
from tests.rules_runtime import EVENT_TS, handle, rule_text, runs
from tests.test_agenda_starting import insert_email

NTFY = "http://127.0.0.1:8002"
SCHEDULE = "{schedule: {cron: '0 8 * * mon-fri'}}"
MONDAY = dt.datetime(2026, 12, 14, 6, 30, tzinfo=dt.UTC)  # 07:30 Madrid, a Monday
HOURS = {"mon": "09:00-14:00, 15:00-18:00"}


def rules(extra=""):
    return {"s": rule_text("s", when=SCHEDULE, then="- calendar.summary: {}", extra=extra)}


def build(settings, tmp_path, files=None, **kw):
    clock = FakeClock(MONDAY)
    app, svc = make_app(settings, clock, tmp_path, files if files is not None else rules(), **kw)
    return app, svc, clock


def fire(app):
    handle(app, Event("schedule", EVENT_TS, None, {"rule_id": "s"}))


def at(h, m=0):  # Monday 2026-12-14, local winter time (UTC+1)
    return dt.datetime(2026, 12, 14, h - 1, m, tzinfo=dt.UTC)


def parse(then):
    text = f"id: t\nwhen: email.received\nthen:\n  - {then}\n"
    return parse_rule(text, "t.yml", registry_with_actions())


# ---- validation ------------------------------------------------------------------------------------


def test_params_must_be_an_empty_mapping():
    parse("calendar.summary: {}")
    with pytest.raises(RuleError, match="unknown calendar.summary key 'x'"):
        parse("calendar.summary: {x: 1}")
    with pytest.raises(RuleError, match=r"calendar.summary takes no parameters: use \{\}"):
        parse("calendar.summary: yes")


def test_timeout_is_15_seconds():
    assert registry_with_actions().get_action("calendar.summary").timeout_s == 15


# ---- execution -------------------------------------------------------------------------------------


@respx.mock
def test_posts_one_message_with_counts(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, working_hours=HOURS)
    insert_event(conn, "m1", at(9, 30), at(10), title="Daily del equipo")
    insert_event(conn, "m2", at(11), at(12), title="Revisión trimestral", location="Sala 2")
    insert_event(
        conn, "a1", "2026-12-13T23:00:00Z", "2026-12-14T23:00:00Z", title="Vacaciones",
        all_day=1, start_date="2026-12-14", end_date="2026-12-15",
    )  # fmt: skip
    fire(app)
    assert route.call_count == 1
    body = json.loads(route.calls[0].request.content)
    assert body["title"] == "Agenda del lunes 14 de diciembre"
    assert body["priority"] == 3 and body["tags"] == ["calendar"]
    assert "09:30-10:00 Daily del equipo" in body["message"]
    assert "Huecos libres (30 min o más)" in body["message"]
    (r,) = runs(conn)
    assert r["status"] == "ok"
    detail = r["result"]["actions"][0]["detail"]
    assert detail == {"meetings": 2, "all_day": 1, "free_slots": 4, "vip_pending": None}


@respx.mock
def test_empty_day_still_posts(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, working_hours=HOURS)
    fire(app)
    assert route.call_count == 1
    assert "Sin reuniones hoy" in json.loads(route.calls[0].request.content)["message"]
    detail = runs(conn)[0]["result"]["actions"][0]["detail"]
    assert detail == {"meetings": 0, "all_day": 0, "free_slots": 2, "vip_pending": None}


@respx.mock
def test_non_working_day_reports_none_slots(settings, tmp_path, conn):
    respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, working_hours={"tue": "09:00-18:00"})
    fire(app)
    detail = runs(conn)[0]["result"]["actions"][0]["detail"]
    assert detail["free_slots"] is None


@respx.mock
def test_vip_section_only_when_email_enabled(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, clock = build(settings, tmp_path, working_hours=HOURS)
    now = clock()
    day = lambda n: (now - dt.timedelta(days=n)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    insert_email(conn, "ana@example.com", "Reunión del jueves", day(1), level="vip")
    insert_email(conn, "old@example.com", "Antiguo", day(3), level="vip")
    insert_email(conn, "arch@example.com", "Archivado", day(1), level="vip", archived_at=day(0))
    insert_email(conn, "n@example.com", "Normal", day(1), level="normal")

    fire(app)  # no email service: no VIP section
    msg = json.loads(route.calls[0].request.content)["message"]
    assert "VIP" not in msg
    assert runs(conn)[0]["result"]["actions"][0]["detail"]["vip_pending"] is None

    app.state.services["email"] = SimpleNamespace(enabled=False)
    fire(app)
    assert "VIP" not in json.loads(route.calls[1].request.content)["message"]

    app.state.services["email"] = SimpleNamespace(enabled=True)
    fire(app)
    msg = json.loads(route.calls[2].request.content)["message"]
    assert "Correo VIP pendiente (1):" in msg and "Ana — Reunión del jueves" in msg
    assert "Antiguo" not in msg and "Archivado" not in msg and "Normal" not in msg
    assert runs(conn)[2]["result"]["actions"][0]["detail"]["vip_pending"] == 1


@respx.mock
def test_enabled_email_without_vip_says_none_pending(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, working_hours=HOURS)
    app.state.services["email"] = SimpleNamespace(enabled=True)
    fire(app)
    assert "Sin correo VIP pendiente" in json.loads(route.calls[0].request.content)["message"]
    assert runs(conn)[0]["result"]["actions"][0]["detail"]["vip_pending"] == 0


@respx.mock
def test_calendar_disabled_is_an_error_and_posts_nothing(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, calendar=False)
    fire(app)
    assert route.call_count == 0
    (r,) = runs(conn)
    assert r["status"] == "error"
    assert r["result"]["actions"][0]["error"] == "calendar disabled"


@respx.mock
def test_missing_service_is_an_error(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path)
    del app.state.services["calendar"]
    fire(app)
    assert route.call_count == 0
    assert runs(conn)[0]["result"]["actions"][0]["error"] == "calendar disabled"


@respx.mock
def test_dry_run_records_would_run_without_posting(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, rules(extra="dry_run: true\n"))
    fire(app)
    assert route.call_count == 0
    (r,) = runs(conn)
    assert r["status"] == "dry_run" and r["result"]["actions"][0]["status"] == "would_run"


@respx.mock
def test_other_triggers_can_run_it(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    files = {"s": rule_text("s", when="email.received", then="- calendar.summary: {}")}
    app, _, _ = build(settings, tmp_path, files)
    handle(app, Event("email.received", EVENT_TS, None, {}))
    assert route.call_count == 1
