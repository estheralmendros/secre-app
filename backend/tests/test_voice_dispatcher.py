"""VoiceDispatcher: matching, answers, run records (specs/phone-signals/prd3.md section 5)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import threading

import httpx
import pytest
import respx

from app.bus import Event
from app.main import create_app
from app.rules.actions import ActionError
from app.rules.registry import default_registry
from app.voice import dispatcher as vd
from app.voice.dispatcher import Answer, VoiceNotifier
from tests.rules_runtime import EVENT_TS

NTFY = "http://127.0.0.1:8002"

COMMANDS = """
commands:
  - id: di
    pattern: "di (?P<algo>.+)"
    examples: ["di hola"]
    then:
      - t.say: {title: "Eco", body: "{{ algo }}|{{ text }}|{{ context.mode }}|{{ event.data.via }}"}
  - id: dos
    pattern: "dos"
    examples: ["dos"]
    then:
      - t.say: {title: "Uno", body: "a"}
      - t.say: {title: "Dos", body: "b"}
  - id: roto
    pattern: "roto"
    examples: ["roto"]
    then:
      - t.fail: {}
      - t.mark: {}
  - id: mudo
    pattern: "mudo"
    examples: ["mudo"]
    then:
      - t.mark: {}
"""


class FakeWs:
    def __init__(self):
        self.sent = []

    async def send_json(self, message):
        self.sent.append(message)

    async def close(self, code=1000):
        pass


def make_registry(marks):
    reg = default_registry()

    async def say(params, actx):
        await actx.notifier.notify(params["title"], params["body"])
        return {}

    async def fail(params, actx):
        raise ActionError("boom")

    async def mark(params, actx):
        marks.append(1)
        return {}

    ok = lambda p: None  # noqa: E731
    reg.register_action("t.say", ok, say)
    reg.register_action("t.fail", ok, fail)
    reg.register_action("t.mark", ok, mark)
    return reg


@pytest.fixture
def marks():
    return []


@pytest.fixture
def vapp(settings, clock, marks):
    reg = make_registry(marks)
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    (settings.rules_dir / "commands.yml").write_text(COMMANDS, encoding="utf-8")
    app = create_app(dataclasses.replace(settings), clock, reg)
    app.state.commands_file.reload()
    ws = FakeWs()
    app.state.ws_hub._sockets[ws] = 1
    app.state.fake_ws = ws
    return app


def dispatch(app, text, via="api", event=None):
    return asyncio.run(app.state.voice.dispatch(text, device_id=3, via=via, event=event))


def rows(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM rule_runs ORDER BY id")]


@respx.mock
def test_api_path_answers_without_ntfy_and_broadcasts_voice(vapp, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
    r = dispatch(vapp, "Di  Hola Mundo")
    assert (r.matched, r.command, r.status) == (True, "di", "ok")
    assert r.answer == Answer("Eco", "Hola Mundo|Di  Hola Mundo|None|api")
    assert not route.called
    (msg,) = vapp.state.fake_ws.sent
    assert msg["voice"] is True and msg["suppressed"] is False and msg["rule"] == "voice:di"
    (run,) = rows(conn)
    assert run["rule"] == "voice:di" and run["status"] == "ok"
    res = json.loads(run["result"])
    assert res["voice"] == {"text": "Di  Hola Mundo", "via": "api", "groups": {"algo": "Hola Mundo"}}
    assert res["would_stop"] is False and res["actions"][0]["status"] == "ok"


@respx.mock
def test_event_path_pushes_to_ntfy_even_in_do_not_disturb(vapp, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
    (vapp.state.settings.rules_dir / "context.yml").write_text(
        "modes:\n  no-molestar: {min_priority: max}\n", encoding="utf-8"
    )
    vapp.state.context_file.reload()
    from app.api.deps import db_slot

    asyncio.run(
        vapp.state.services["context"].set_mode(
            "no-molestar", manual=True, until=None, origin="t", device_id=None, db_slot=lambda: db_slot(vapp)
        )
    )
    ev = Event("voice.command", EVENT_TS, 3, {"text": "di hola"})
    asyncio.run(vapp.state.voice.handle_event(ev))
    assert route.called
    assert vapp.state.fake_ws.sent[-1]["suppressed"] is False
    assert "voice" not in vapp.state.fake_ws.sent[-1]
    assert rows(conn)[0]["rule"] == "voice:di"


@respx.mock
def test_no_match_records_voice_rule_with_suggestions(vapp, conn):
    respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
    r = dispatch(vapp, "dii hola")
    assert r.status == "no_match" and not r.matched and r.command is None
    assert r.suggestions and r.answer.body.startswith("No te he entendido. ¿Quizás: «")
    (run,) = rows(conn)
    assert run["rule"] == "voice:" and run["status"] == "no_match"


def test_no_match_without_suggestions_gives_examples_and_without_commands_says_so(vapp):
    r = dispatch(vapp, "zzzzzzzzzz qqqqqqqqq")
    assert r.answer.body == "No te he entendido. Prueba, por ejemplo, «di hola» o «dos»."
    (vapp.state.settings.rules_dir / "commands.yml").unlink()
    vapp.state.commands_file.reload()
    r = dispatch(vapp, "zzz")
    assert r.answer.body == "No hay comandos de voz configurados (commands.yml)."


def test_error_gives_fallback_and_next_action_still_runs(vapp, conn, marks):
    r = dispatch(vapp, "roto")
    assert r.status == "error"
    assert r.answer == Answer("Asistente", "No he podido completar «roto». Detalle en /api/v1/runs.")
    assert marks == [1]
    (run,) = rows(conn)
    assert run["status"] == "error" and run["error"] == "t.fail: boom"


def test_ok_without_notification_says_hecho(vapp):
    assert dispatch(vapp, "mudo").answer == Answer("Asistente", "Hecho.")


def test_two_notifications_are_concatenated(vapp):
    assert dispatch(vapp, "dos").answer == Answer("Uno", "a\n\nDos\nb")


def test_matching_runs_in_a_worker_thread(vapp, monkeypatch):
    seen = {}
    real_match, real_suggest = vd.match_command, vd.suggest

    def spy_match(*a, **k):
        seen["match"] = threading.current_thread()
        return real_match(*a, **k)

    def spy_suggest(*a, **k):
        seen["suggest"] = threading.current_thread()
        return real_suggest(*a, **k)

    monkeypatch.setattr(vd, "match_command", spy_match)
    monkeypatch.setattr(vd, "suggest", spy_suggest)
    dispatch(vapp, "zzzzzzzzzzzz")
    assert seen["match"] is not threading.main_thread()
    assert seen["suggest"] is not threading.main_thread()


def test_commands_are_read_once_per_call(vapp, monkeypatch):
    old = vapp.state.commands_file.current
    real = vd.match_command

    def swap(commands, n, **k):
        (vapp.state.settings.rules_dir / "commands.yml").write_text(
            'commands:\n  - id: otro\n    pattern: "di (?P<algo>.+)"\n    examples: ["di hola"]\n'
            "    then:\n      - t.mark: {}\n",
            encoding="utf-8",
        )
        vapp.state.commands_file.reload()  # a reload during the dispatch
        return real(commands, n, **k)

    monkeypatch.setattr(vd, "match_command", swap)
    assert dispatch(vapp, "di hola").command == "di"
    assert vapp.state.commands_file.current is not old
    assert dispatch(vapp, "di hola").command == "otro"


def test_invalid_event_data_records_nothing(vapp, conn, caplog):
    for data in ({}, {"text": 3}, {"text": "   "}):
        asyncio.run(vapp.state.voice.handle_event(Event("voice.command", EVENT_TS, 3, data)))
    assert conn.execute("SELECT COUNT(*) FROM rule_runs").fetchone()[0] == 0
    assert "voice.command event" in caplog.text


def test_answer_is_cut_at_a_line_boundary():
    n = VoiceNotifier(None, rule="voice:x", forward_to_ntfy=False)  # type: ignore[arg-type]
    n.captured.append(Answer("T", "\n".join(["é" * 100] * 60)))
    out = n.answer()
    assert len(out.body.encode()) <= vd.BODY_MAX_BYTES
    assert out.body.endswith("é" * 100)


def test_answer_is_none_without_captured_notifications():
    assert VoiceNotifier(None, rule="r", forward_to_ntfy=False).answer() is None  # type: ignore[arg-type]


def test_an_exception_in_the_action_loop_does_not_leave_the_run_running(vapp, conn, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("kaput")

    monkeypatch.setattr(vd, "execute_action", boom)
    with pytest.raises(RuntimeError):
        dispatch(vapp, "di hola")
    (run,) = rows(conn)
    assert run["status"] == "error" and run["error"] == "unexpected error"


def test_event_and_run_rows_are_written_in_one_transaction(vapp, conn, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no run row")

    monkeypatch.setattr(vd, "insert_rule_run", boom)
    with pytest.raises(RuntimeError):
        dispatch(vapp, "di hola")
    assert conn.execute("SELECT COUNT(*) FROM rule_events").fetchone()[0] == 0


def test_voice_run_writes_touch_the_runs_topic(vapp, conn, monkeypatch):
    touches = []
    monkeypatch.setattr(vapp.state.changes, "touch", lambda *t: touches.append(t))
    dispatch(vapp, "texto que no es ningun comando")
    assert touches and all(t == ("runs",) for t in touches)
