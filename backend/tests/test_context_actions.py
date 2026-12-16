"""context.set_mode / context.clear_override (specs/phone-signals/prd4.md section 5), through the runner."""

from __future__ import annotations

import datetime as dt
import json

import httpx
import pytest
import respx

from app.bus import Event
from app.context.plugin import mode_display, origin_for, resolve_mode
from app.rules.model import RuleError, parse_rule
from tests.conftest import DEFAULT_NOW, FakeClock
from tests.rules_helpers import registry_with_actions
from tests.rules_runtime import EVENT_TS, build_app, handle, rule_text, runs

NTFY = "http://127.0.0.1:8002"
CONTEXT_YML = """\
modes:
  casa: {min_priority: min}
  trabajo: {min_priority: default}
  no-molestar: {min_priority: high, aliases: ["no molestar", "silencio"]}
override_max_hours: 12
"""
H = dt.timedelta(hours=1)


def parse(then):
    return parse_rule(f"id: t\nwhen: email.received\nthen:\n  - {then}\n", "t.yml", registry_with_actions())


def make(settings, then, now=DEFAULT_NOW, **kw):
    clock = FakeClock(now)
    app = build_app(settings, clock, {"r": rule_text("r", then=then)}, **kw)
    (settings.rules_dir / "context.yml").write_text(CONTEXT_YML, encoding="utf-8")
    app.state.context_file.reload()
    return app


def fire(app, **data):
    handle(app, Event("email.received", EVENT_TS, 3, data))


def last(conn):
    r = runs(conn)[-1]
    return r, r["result"]["actions"][0]


def rows(conn):
    return {r["key"]: dict(r) for r in conn.execute("SELECT * FROM context_state")}


def published(app):
    q, out = app.state.bus._queue, []
    while not q.empty():
        out.append(q.get_nowait())
    return [e for e in out if e.type == "context.changed"]


def sent(route):
    return [json.loads(c.request.content) for c in route.calls]


# ---- pure helpers ------------------------------------------------------------------------------------


@pytest.fixture
def config(tmp_path):
    from app.context.config import parse_context_config

    return parse_context_config(CONTEXT_YML)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("casa", "casa"), ("CASA", "casa"), ("no molestar", "no-molestar"), ("No Molestar", "no-molestar"),
     ("no-molestar", "no-molestar"), ("Silencio", "no-molestar"), (" trabajo ", "trabajo"),
     ("", None), ("oficina", None)],
)  # fmt: skip
def test_resolve_mode(config, text, expected):
    assert resolve_mode(config, text) == expected


def test_mode_display_and_origin(config):
    assert mode_display(config, "no-molestar") == "no molestar"
    assert mode_display(config, "casa") == "casa"
    assert mode_display(config, "otro") == "otro"
    assert origin_for("voice:modo") == "voice:modo"
    assert origin_for("mi-regla") == "rule:mi-regla"


# ---- validation --------------------------------------------------------------------------------------


def test_validation_and_timeouts():
    reg = registry_with_actions()
    assert reg.get_action("context.set_mode").timeout_s == 5
    assert reg.get_action("context.clear_override").timeout_s == 5
    parse("context.set_mode: {mode: no-molestar}")
    parse('context.set_mode: {mode: "{{ modo }}", until: "{{ hasta }}", manual: true}')
    parse("context.clear_override: {}")
    with pytest.raises(RuleError, match="'until' needs manual: true"):
        parse("context.set_mode: {mode: casa, until: 'hasta las 8'}")
    with pytest.raises(RuleError, match="'until' needs manual: true"):
        parse("context.set_mode: {mode: casa, until: 'hasta las 8', manual: false}")
    for bad in (
        "context.set_mode: {}", "context.set_mode: casa", "context.set_mode: {mode: ''}",
        "context.set_mode: {mode: 3}", "context.set_mode: {mode: casa, manual: 'yes'}",
        "context.set_mode: {mode: casa, manual: true, until: 3}", "context.set_mode: {mode: casa, x: 1}",
        "context.clear_override: {x: 1}", "context.clear_override: yes",
    ):  # fmt: skip
        with pytest.raises(RuleError):
            parse(bad)


# ---- context.set_mode --------------------------------------------------------------------------------


@respx.mock
def test_automatic_is_silent_records_origin_and_publishes(settings, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = make(settings, "- context.set_mode: {mode: Trabajo}")
    fire(app)
    r, a = last(conn)
    assert r["status"] == "ok", r["error"]
    assert a["detail"] == {
        "mode": "trabajo",
        "manual": False,
        "until": None,
        "capped": False,
        "changed": True,
    }
    assert route.call_count == 0
    assert rows(conn)["mode_auto"]["value"] == "trabajo"
    assert (rows(conn)["mode_auto"]["origin"], rows(conn)["mode_auto"]["device_id"]) == ("rule:r", 3)
    (ev,) = published(app)
    assert ev.data == {"key": "mode", "old": None, "new": "trabajo", "source": "auto", "origin": "rule:r"}


@respx.mock
def test_automatic_during_override_changes_nothing_effective_and_is_silent(settings, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = make(settings, "- context.set_mode: {mode: casa}")
    svc = app.state.services["context"]
    import asyncio

    from tests.test_context_service import slot

    asyncio.run(
        svc.set_mode("no-molestar", manual=True, until=None, origin="api", device_id=None, db_slot=slot)
    )
    published(app)
    fire(app)
    _, a = last(conn)
    assert a["detail"]["changed"] is False
    assert svc.snapshot(DEFAULT_NOW).mode.value == "no-molestar"
    assert published(app) == [] and route.call_count == 0


@respx.mock
def test_manual_alias_until_clock_tomorrow(settings, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    now = dt.datetime(2026, 12, 9, 21, 0, tzinfo=dt.UTC)  # 22:00 Madrid
    app = make(settings, '- context.set_mode: {mode: "{{ modo }}", until: "{{ hasta }}", manual: true}', now)
    fire(app, modo="No Molestar", hasta="hasta las 8")
    r, a = last(conn)
    assert r["status"] == "ok", r["error"]
    assert a["detail"] == {
        "mode": "no-molestar", "manual": True, "until": "2026-12-10T07:00:00Z",
        "capped": False, "changed": True,
    }  # fmt: skip
    (msg,) = sent(route)
    assert (msg["title"], msg["message"]) == ("Modo", "Modo no molestar hasta mañana a las 08:00.")
    assert rows(conn)["mode_manual"]["origin"] == "rule:r"
    assert rows(conn)["mode_manual"]["device_id"] == 3
    assert published(app)[-1].data["source"] == "manual"


@respx.mock
def test_manual_same_day_and_iso_until(settings, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = make(settings, '- context.set_mode: {mode: silencio, until: "{{ hasta }}", manual: true}')
    fire(app, hasta="hasta las 9:30")  # 08:00 Madrid now -> today
    assert sent(route)[0]["message"] == "Modo no molestar hasta las 09:30."
    fire(app, hasta="2026-12-09T09:00:00+01:00")
    assert last(conn)[1]["detail"]["until"] == "2026-12-09T08:00:00Z"
    assert sent(route)[1]["message"] == "Modo no molestar hasta las 09:00."


@respx.mock
def test_manual_without_until_uses_the_cap_and_capped_message(settings, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = make(settings, '- context.set_mode: {mode: casa, until: "{{ hasta }}", manual: true}')
    fire(app, hasta="")
    _, a = last(conn)
    assert a["detail"]["until"] == "2026-12-09T19:00:00Z" and a["detail"]["capped"] is False
    fire(app, hasta="durante 20 horas")
    _, a = last(conn)
    assert a["detail"]["capped"] is True and a["detail"]["until"] == "2026-12-09T19:00:00Z"
    assert sent(route)[1]["message"] == "Modo casa hasta las 20:00 (máximo 12 h)."


@respx.mock
def test_unknown_mode(settings, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = make(settings, '- context.set_mode: {mode: "{{ m }}", manual: true}')
    fire(app, m="playa")
    r, a = last(conn)
    assert r["status"] == "error" and a["error"] == "unknown mode: playa"
    assert sent(route)[0]["message"] == "No conozco el modo «playa». Modos: casa, trabajo, no molestar."
    assert rows(conn) == {}
    app = make(settings, '- context.set_mode: {mode: "{{ m }}"}')
    fire(app, m="playa")
    assert last(conn)[1]["error"] == "unknown mode: playa" and route.call_count == 1  # automatic: silent


@respx.mock
def test_bad_or_past_until_notifies_then_fails(settings, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = make(settings, '- context.set_mode: {mode: casa, until: "{{ hasta }}", manual: true}')
    fire(app, hasta="cuando quieras")
    r, a = last(conn)
    assert r["status"] == "error" and "No entiendo «cuando quieras»" in sent(route)[0]["message"]
    fire(app, hasta="2020-01-01T00:00:00+00:00")
    assert last(conn)[0]["status"] == "error"
    assert sent(route)[1]["message"] == "La hora indicada ya ha pasado."
    assert rows(conn) == {}


@respx.mock
def test_naive_iso_until_is_parsed_as_relative_text_and_fails(settings, conn):
    respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = make(settings, '- context.set_mode: {mode: casa, until: "{{ hasta }}", manual: true}')
    fire(app, hasta="2026-12-09T10:00:00")
    assert last(conn)[0]["status"] == "error"


# ---- context.clear_override --------------------------------------------------------------------------


@respx.mock
def test_clear_restores_the_automatic_mode(settings, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = make(settings, "- context.clear_override: {}")
    import asyncio

    from tests.test_context_service import slot

    svc = app.state.services["context"]
    asyncio.run(svc.set_mode("casa", manual=False, until=None, origin="api", device_id=None, db_slot=slot))
    asyncio.run(
        svc.set_mode("no-molestar", manual=True, until=None, origin="api", device_id=None, db_slot=slot)
    )
    published(app)
    fire(app)
    r, a = last(conn)
    assert r["status"] == "ok", r["error"]
    assert a["detail"] == {"cleared": True, "mode": "casa"}
    assert sent(route)[0]["title"] == "Modo" and sent(route)[0]["message"] == "Modo automático: casa."
    (ev,) = published(app)
    assert ev.data["new"] == "casa" and ev.data["origin"] == "rule:r" and ev.data["source"] == "manual"
    fire(app)
    assert last(conn)[1]["detail"] == {"cleared": False, "mode": "casa"}
    assert sent(route)[1]["message"] == "No había ningún modo manual activo. Modo actual: casa."


@respx.mock
def test_clear_with_no_mode_at_all(settings, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "a"}))
    app = make(settings, "- context.clear_override: {}")
    fire(app)
    assert last(conn)[1]["detail"] == {"cleared": False, "mode": None}
    assert sent(route)[0]["message"] == "No había ningún modo manual activo."
    import asyncio

    from tests.test_context_service import slot

    asyncio.run(
        app.state.services["context"].set_mode(
            "casa", manual=True, until=None, origin="api", device_id=None, db_slot=slot
        )
    )
    fire(app)
    assert last(conn)[1]["detail"] == {"cleared": True, "mode": None}
    assert sent(route)[1]["message"] == "Modo automático (ningún modo fijado)."


def test_without_the_context_service(settings, conn):
    app = make(settings, "- context.clear_override: {}")
    del app.state.services["context"]
    fire(app)
    r, a = last(conn)
    assert r["status"] == "error" and a["error"] == "context disabled"


def test_clear_override_without_db_slot_is_an_action_error():
    import asyncio
    from types import SimpleNamespace

    from app.context.plugin import clear_override_execute
    from app.rules.actions import ActionError

    ctx = SimpleNamespace(services={"context": SimpleNamespace()}, db_slot=None)
    with pytest.raises(ActionError, match="database not available"):
        asyncio.run(clear_override_execute({}, ctx))
