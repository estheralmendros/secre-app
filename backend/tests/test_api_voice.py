"""POST /api/v1/voice, GET /api/v1/voice/commands and the voice.command event path."""

from __future__ import annotations

import json
import time

import httpx
import respx

NTFY = "http://127.0.0.1:8002"


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def write_commands(app, text):
    (app.state.settings.rules_dir / "commands.yml").write_text(text, encoding="utf-8")
    app.state.commands_file.reload()


GOOD = (
    'commands:\n  - id: hola\n    pattern: "hola (?P<x>.+)"\n    examples: ["hola mundo"]\n'
    '    then:\n      - notify: {title: "Saludo", body: "Hola {{ x }}"}\n'
)


@respx.mock
def test_requires_a_token(client):
    assert client.post("/api/v1/voice", json={"text": "hola"}).status_code == 401
    assert client.get("/api/v1/voice/commands").status_code == 401


@respx.mock
def test_happy_path_returns_the_answer_and_does_not_push(paired_client, app):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
    write_commands(app, GOOD)
    r = paired_client.post("/api/v1/voice", json={"text": "  Hola Mundo "})
    assert r.status_code == 200
    body = r.json()
    assert body["matched"] is True and body["command"] == "hola" and body["status"] == "ok"
    assert body["answer"] == {"title": "Saludo", "body": "Hola Mundo"}
    assert body["suggestions"] == []
    assert not route.called
    runs = paired_client.get("/api/v1/runs", params={"rule": "voice:hola"}).json()["runs"]
    assert runs[0]["id"] == body["run_id"]


def test_no_match(paired_client, app):
    write_commands(app, GOOD)
    body = paired_client.post("/api/v1/voice", json={"text": "hola"}).json()
    assert body["matched"] is False and body["command"] is None and body["status"] == "no_match"
    assert body["answer"]["title"] == "Asistente"
    assert body["suggestions"] == []
    assert body["answer"]["body"] == "No te he entendido. Prueba, por ejemplo, «hola mundo»."
    runs = paired_client.get("/api/v1/runs", params={"rule": "voice:"}).json()["runs"]
    assert [(r["id"], r["status"]) for r in runs] == [(body["run_id"], "no_match")]


def test_validation_errors(paired_client):
    for payload in ({"text": ""}, {"text": "   "}, {"text": "x" * 501}):
        r = paired_client.post("/api/v1/voice", json=payload)
        assert r.status_code == 422
        err = r.json()["error"]
        assert err["code"] == "VALIDATION_ERROR"
        assert err["message"] == "El texto debe tener entre 1 y 500 caracteres."
        assert err["details"]["fields"]["text"] == err["message"]
    assert paired_client.post("/api/v1/voice", json={"text": "a", "x": 1}).status_code == 422
    assert paired_client.post("/api/v1/voice", json={}).status_code == 422


def test_commands_listing_and_broken_file_keeps_old_commands(paired_client, app):
    write_commands(app, GOOD)
    body = paired_client.get("/api/v1/voice/commands").json()
    assert body["commands"] == [{"id": "hola", "description": "", "examples": ["hola mundo"]}]
    assert body["config"]["error"] is None and body["config"]["present"] is True
    assert body["config"]["file"] == "commands.yml" and body["config"]["loaded_at"]
    write_commands(app, GOOD.replace("hola (?P<x>.+)", "hola (?P<x>.+"))
    body = paired_client.get("/api/v1/voice/commands").json()
    assert body["config"]["error"] and body["config"]["line"]
    assert [c["id"] for c in body["commands"]] == ["hola"]
    answer = paired_client.post("/api/v1/voice", json={"text": "hola mundo"}).json()
    assert answer["matched"] is True


@respx.mock
def test_event_path_pushes_to_ntfy(paired_client, app):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
    write_commands(app, GOOD)
    r = paired_client.post("/api/v1/events", json={"type": "voice.command", "data": {"text": "hola mundo"}})
    assert r.status_code == 202
    assert _wait(lambda: route.called)
    sent = json.loads(route.calls.last.request.content)
    assert sent["title"] == "Saludo" and sent["message"] == "Hola mundo"
