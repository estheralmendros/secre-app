"""calendar.summary action (specs/calendar/prd3.md section 4): through the runner, ntfy via respx."""

from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import httpx
import pytest
import respx

from app.agenda.related import RELATED_MAX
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


def test_params_must_be_a_mapping_of_known_keys():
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
    assert detail == {"day": "2026-12-14", "meetings": 2, "all_day": 1, "free_slots": 4, "vip_pending": None}


@respx.mock
def test_empty_day_still_posts(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, working_hours=HOURS)
    fire(app)
    assert route.call_count == 1
    assert "Sin reuniones hoy" in json.loads(route.calls[0].request.content)["message"]
    detail = runs(conn)[0]["result"]["actions"][0]["detail"]
    assert detail == {"day": "2026-12-14", "meetings": 0, "all_day": 0, "free_slots": 2, "vip_pending": None}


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


# ---- phone signals prd4 sections 1-3 -----------------------------------------------------------------

ALL_WEEK = {"mon": "09:00-14:00, 15:00-18:00", "tue": "09:00-14:00, 15:00-18:00"}


def rules_then(then):
    return {"s": rule_text("s", when=SCHEDULE, then=then)}


def sent(route, i=-1):
    return json.loads(route.calls[i].request.content)


def action_result(conn):
    return runs(conn)[0]["result"]["actions"][0]


def test_summary_validation_of_day_and_bypass_mode():
    parse("calendar.summary: {day: mañana}")
    parse("calendar.summary: {day: '{{ dia }}', bypass_mode: true}")
    parse("calendar.summary: {bypass_mode: false}")
    with pytest.raises(RuleError, match="bypass_mode"):
        parse("calendar.summary: {bypass_mode: 'yes'}")
    with pytest.raises(RuleError, match="bypass_mode"):
        parse("calendar.summary: {bypass_mode: '{{ x }}'}")
    with pytest.raises(RuleError, match="day"):
        parse("calendar.summary: {day: 3}")
    with pytest.raises(RuleError, match="unknown calendar.summary key 'x'"):
        parse("calendar.summary: {x: 1}")


@respx.mock
def test_summary_other_day_has_no_vip_and_its_own_title(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(
        settings, tmp_path, rules_then("- calendar.summary: {day: mañana}"), working_hours=ALL_WEEK
    )
    app.state.services["email"] = SimpleNamespace(enabled=True)
    insert_event(conn, "m1", at(10) + dt.timedelta(days=1), at(11) + dt.timedelta(days=1), title="Revisión")
    fire(app)
    body = sent(route)
    assert body["title"] == "Agenda del martes 15 de diciembre"
    assert "VIP" not in body["message"] and "10:00-11:00 Revisión" in body["message"]
    detail = action_result(conn)["detail"]
    assert detail == {"day": "2026-12-15", "meetings": 1, "all_day": 0, "free_slots": 3, "vip_pending": None}


@respx.mock
def test_summary_other_day_empty_wording_and_part_ignored(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    then = "- calendar.summary: {day: mañana por la tarde}"
    app, _, _ = build(settings, tmp_path, rules_then(then), working_hours=HOURS)
    fire(app)
    assert sent(route)["message"] == "Sin reuniones\nNo hay horario laboral ese día"


@respx.mock
def test_summary_empty_day_means_today_and_today_keeps_detail_day(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    then = "- calendar.summary: {day: '{{ nada | default(\"\") }}'}"
    app, _, _ = build(settings, tmp_path, rules_then(then), working_hours=HOURS)
    fire(app)
    assert sent(route)["title"] == "Agenda del lunes 14 de diciembre"
    assert "Sin reuniones hoy" in sent(route)["message"]
    assert action_result(conn)["detail"]["day"] == "2026-12-14"


@respx.mock
def test_summary_bad_day_notifies_then_errors(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(
        settings, tmp_path, rules_then("- calendar.summary: {day: el juebes}"), working_hours=HOURS
    )
    fire(app)
    body = sent(route)
    assert body["title"] == "Agenda" and body["tags"] == ["calendar"]
    assert body["message"].startswith("No entiendo la fecha «el juebes»")
    (r,) = runs(conn)
    assert r["status"] == "error"
    assert r["result"]["actions"][0]["error"] == "invalid day: el juebes"


@respx.mock
def test_summary_out_of_range_day_notifies_the_limit(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(
        settings, tmp_path, rules_then("- calendar.summary: {day: '2027-02-01'}"), working_hours=HOURS
    )
    fire(app)
    assert sent(route)["message"] == "Solo puedo mirar desde hoy hasta el 12/01."
    assert action_result(conn)["error"] == "invalid day: 2027-02-01"


@respx.mock
@pytest.mark.parametrize("then, pushed", [("{}", False), ("{bypass_mode: true}", True)])
def test_summary_bypass_mode_against_a_quiet_mode(settings, tmp_path, conn, then, pushed):
    from app.context.service import ModePolicy

    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, rules_then(f"- calendar.summary: {then}"), working_hours=HOURS)
    app.state.notifier.mode_policy = lambda now: ModePolicy("no-molestar", "high")
    fire(app)
    assert route.called is pushed
    assert runs(conn)[0]["status"] == "ok"


@respx.mock
def test_summary_parse_error_notification_is_bypassed_too(settings, tmp_path, conn):
    from app.context.service import ModePolicy

    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    then = "- calendar.summary: {day: el juebes, bypass_mode: true}"
    app, _, _ = build(settings, tmp_path, rules_then(then), working_hours=HOURS)
    app.state.notifier.mode_policy = lambda now: ModePolicy("no-molestar", "high")
    fire(app)
    assert route.called


# ---- calendar.free_slots ---------------------------------------------------------------------------


def test_free_slots_validation_and_timeout():
    parse("calendar.free_slots: {}")
    parse("calendar.free_slots: {day: '{{ dia }}', min_minutes: 60}")
    for bad in ("{min_minutes: 4}", "{min_minutes: 481}", "{min_minutes: '30'}", "{min_minutes: true}",
                "{day: 3}", "{x: 1}"):  # fmt: skip
        with pytest.raises(RuleError):
            parse(f"calendar.free_slots: {bad}")
    with pytest.raises(RuleError, match="calendar.free_slots takes no parameters"):
        parse("calendar.free_slots: yes")
    assert registry_with_actions().get_action("calendar.free_slots").timeout_s == 15


@respx.mock
def test_free_slots_today_floors_at_now(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, clock = build(settings, tmp_path, rules_then("- calendar.free_slots: {}"), working_hours=HOURS)
    clock.now = at(9, 45)
    insert_event(conn, "m1", at(11), at(12))
    insert_event(conn, "t1", at(13), at(14), transparent=1)
    fire(app)
    body = sent(route)
    assert body["title"] == "Huecos libres: hoy, lunes 14 de diciembre"
    assert body["tags"] == ["calendar"] and body["priority"] == 3
    assert body["message"] == "09:45-11:00 (75 min)\n12:00-14:00 (120 min)\n15:00-18:00 (180 min)"
    assert action_result(conn)["detail"] == {"day": "2026-12-14", "part": None, "free_slots": 3}


@respx.mock
def test_free_slots_part_of_day_replaces_working_hours(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    then = "- calendar.free_slots: {day: sábado por la tarde}"
    app, _, _ = build(settings, tmp_path, rules_then(then), working_hours=HOURS)
    sat = dt.timedelta(days=5)
    insert_event(conn, "m1", at(15) + sat, at(16) + sat)
    insert_event(conn, "t1", at(17) + sat, at(18) + sat, transparent=1)
    fire(app)
    body = sent(route)
    assert body["title"] == "Huecos libres: sábado 19 de diciembre (tarde)"
    assert body["message"] == "14:00-15:00 (60 min)\n16:00-20:00 (240 min)"
    assert action_result(conn)["detail"] == {"day": "2026-12-19", "part": "tarde", "free_slots": 2}


@respx.mock
def test_free_slots_part_of_day_on_the_spring_dst_day(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    clock = FakeClock(dt.datetime(2027, 3, 22, 6, 30, tzinfo=dt.UTC))  # Monday; Sunday 28th is the DST day
    app, _ = make_app(
        settings, clock, tmp_path, rules_then("- calendar.free_slots: {day: domingo por la mañana}")
    )
    insert_event(
        conn,
        "m",
        dt.datetime(2027, 3, 28, 8, 0, tzinfo=dt.UTC),
        dt.datetime(2027, 3, 28, 9, 0, tzinfo=dt.UTC),
    )
    fire(app)
    body = sent(route)
    assert body["title"] == "Huecos libres: domingo 28 de marzo (mañana)"
    assert body["message"] == "08:00-10:00 (120 min)\n11:00-14:00 (180 min)"  # 10:00-11:00 CEST is busy


@respx.mock
def test_free_slots_non_working_day_and_min_minutes(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(
        settings, tmp_path, rules_then("- calendar.free_slots: {day: sábado}"), working_hours=HOURS
    )
    fire(app)
    assert "No hay horario laboral ese día" in sent(route)["message"]
    assert action_result(conn)["detail"] == {"day": "2026-12-19", "part": None, "free_slots": None}


@respx.mock
def test_free_slots_min_minutes_is_respected_and_defaults_to_config(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    then = "- calendar.free_slots: {day: martes, min_minutes: 400}"
    app, _, _ = build(settings, tmp_path, rules_then(then), working_hours=ALL_WEEK)
    fire(app)
    assert sent(route)["message"] == "Sin huecos libres de 400 min o más"
    assert action_result(conn)["detail"]["free_slots"] == 0


@respx.mock
def test_free_slots_bad_and_out_of_range_days(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(
        settings, tmp_path, rules_then("- calendar.free_slots: {day: '2027-02-01'}"), working_hours=HOURS
    )
    fire(app)
    assert sent(route)["message"] == "Solo puedo mirar desde hoy hasta el 12/01."
    assert sent(route)["title"] == "Agenda"
    assert action_result(conn)["error"] == "invalid day: 2027-02-01"


@respx.mock
def test_free_slots_calendar_disabled(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, rules_then("- calendar.free_slots: {}"), calendar=False)
    fire(app)
    assert not route.called
    assert action_result(conn)["error"] == "calendar disabled"


# ---- calendar.next ---------------------------------------------------------------------------------


def test_next_validation_and_timeout():
    parse("calendar.next: {}")
    with pytest.raises(RuleError, match="unknown calendar.next key 'x'"):
        parse("calendar.next: {x: 1}")
    assert registry_with_actions().get_action("calendar.next").timeout_s == 15


@respx.mock
def test_next_picks_the_earliest_upcoming_with_related(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, rules_then("- calendar.next: {}"), working_hours=HOURS)
    insert_event(conn, "past", at(6), at(7), title="Ya pasada")  # starts before now (07:30 Madrid)
    insert_event(conn, "prog", at(7), at(8), title="En curso")
    insert_event(conn, "ad", "2026-12-13T23:00:00Z", "2026-12-14T23:00:00Z", title="Todo el día", all_day=1,
                 start_date="2026-12-14", end_date="2026-12-15")  # fmt: skip
    insert_event(conn, "tr", at(8), at(8, 30), title="Libre", transparent=1)
    insert_event(conn, "late", at(15), at(16), title="Tarde")
    insert_event(
        conn, "d", at(9, 30), at(10), title="Daily", location="Meet", attendees='["ana@example.com"]'
    )
    insert_event(
        conn, "tomorrow", at(9) + dt.timedelta(days=1), at(10) + dt.timedelta(days=1), title="Mañana"
    )
    insert_email(conn, "ana@example.com", "Presupuesto Q1", "2026-12-13T10:00:00Z")
    fire(app)
    body = sent(route)
    assert body["title"] == "Próxima reunión: 09:30 Daily"
    assert body["message"] == (
        "09:30-10:00 · Meet\nEmpieza en 2 h 0 min\nCorreos relacionados:\nAna — Presupuesto Q1"
    )
    assert action_result(conn)["detail"] == {"event_id": "d", "start": "2026-12-14T08:30:00Z", "related": 1}


@respx.mock
def test_next_event_at_midnight_tomorrow_is_not_today(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, rules_then("- calendar.next: {}"), working_hours=HOURS)
    midnight = dt.datetime(2026, 12, 14, 23, 0, tzinfo=dt.UTC)  # 00:00 Madrid on Tuesday
    insert_event(conn, "mid", midnight, midnight + dt.timedelta(hours=1), title="Medianoche")
    fire(app)
    assert sent(route)["message"] == "No te quedan reuniones hoy."
    assert action_result(conn)["detail"] == {"event_id": None, "start": None, "related": 0}


@respx.mock
def test_next_related_lines_are_limited_to_related_max(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, rules_then("- calendar.next: {}"), working_hours=HOURS)
    insert_event(conn, "d", at(9, 30), at(10), title="Daily", attendees='["ana@example.com"]')
    for i in range(RELATED_MAX + 2):
        insert_email(conn, "ana@example.com", f"Asunto {i}", f"2026-12-13T10:0{i}:00Z")
    fire(app)
    lines = sent(route)["message"].split("Correos relacionados:\n")[1].split("\n")
    assert len(lines) == RELATED_MAX
    assert action_result(conn)["detail"]["related"] == RELATED_MAX


@respx.mock
def test_next_none_left_today(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, rules_then("- calendar.next: {}"), working_hours=HOURS)
    insert_event(conn, "tomorrow", at(9) + dt.timedelta(days=1), at(10) + dt.timedelta(days=1))
    fire(app)
    body = sent(route)
    assert (body["title"], body["message"]) == ("Agenda", "No te quedan reuniones hoy.")
    assert action_result(conn)["detail"] == {"event_id": None, "start": None, "related": 0}


@respx.mock
def test_next_calendar_disabled(settings, tmp_path, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app, _, _ = build(settings, tmp_path, rules_then("- calendar.next: {}"), calendar=False)
    fire(app)
    assert not route.called
    assert action_result(conn)["error"] == "calendar disabled"
