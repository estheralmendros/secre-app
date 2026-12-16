"""GET /api/v1/context, PUT/DELETE /api/v1/context/mode (specs/phone-signals/prd2.md section 3)."""

import asyncio
import time

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import db
from app.bus import Event
from tests.conftest import LOGIN, pair_device

NOW = "2026-12-09T07:00:00Z"


def _wait(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def changed(app):
    """``context.changed`` events seen by the real consumer."""
    seen: list[Event] = []

    async def handler(ev: Event) -> None:
        if ev.type == "context.changed":
            seen.append(ev)

    app.state.bus.subscribe(handler)
    return seen


def test_requires_a_device_token(client):
    assert client.get("/api/v1/context").status_code == 401
    assert client.put("/api/v1/context/mode", json={"mode": "casa"}).status_code == 401
    assert client.delete("/api/v1/context/mode").status_code == 401


def test_get_on_an_empty_state(paired_client):
    r = paired_client.get("/api/v1/context")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == {
        "value": None,
        "source": None,
        "min_priority": "min",
        "override": None,
        "auto": None,
    }
    empty = {
        "value": None,
        "last_value": None,
        "stale": False,
        "set_at": None,
        "expires_at": None,
        "origin": None,
        "device": None,
    }
    assert body["location"] == empty and body["network"] == empty
    assert [m["id"] for m in body["modes"]] == ["casa", "trabajo", "no-molestar"]
    assert body["modes"][2] == {
        "id": "no-molestar",
        "min_priority": "high",
        "aliases": ["no molestar", "silencio"],
    }
    assert body["config"]["file"] == "context.yml"
    assert body["config"]["present"] is True and body["config"]["error"] is None


def test_get_exposes_networks_places_and_override_max_hours(paired_client):
    body = paired_client.get("/api/v1/context").json()
    assert body["networks"] == [
        {"ssid": "MiCasa_5G", "name": "casa", "location": "casa"},
        {"ssid": "Empresa-Corp", "name": "oficina", "location": "oficina"},
    ]
    assert body["places"] == ["casa", "oficina"]
    assert body["override_max_hours"] == 12


def test_context_without_a_file_has_empty_lists_and_the_default_cap(app, paired_client):
    (app.state.settings.rules_dir / "context.yml").unlink()
    app.state.context_file.reload()
    body = paired_client.get("/api/v1/context").json()
    assert body["networks"] == [] and body["places"] == [] and body["override_max_hours"] == 12


def test_mode_responses_include_the_config_lists(paired_client):
    put = paired_client.put("/api/v1/context/mode", json={"mode": "casa"}).json()
    assert put["places"] == ["casa", "oficina"] and len(put["networks"]) == 2
    deleted = paired_client.delete("/api/v1/context/mode").json()
    assert deleted["override_max_hours"] == 12


def test_get_after_events_shows_devices_and_stale_flags(paired_client, clock):
    r = paired_client.post(
        "/api/v1/events", json={"type": "context.wifi_connected", "data": {"ssid": "MiCasa_5G"}}
    )
    assert r.status_code == 202
    assert _wait(lambda: paired_client.get("/api/v1/context").json()["network"]["value"] == "casa")
    body = paired_client.get("/api/v1/context").json()
    device = {"id": paired_client.device["id"], "name": paired_client.device["name"]}
    assert body["network"]["device"] == device
    assert body["network"]["origin"] == "event:context.wifi_connected"
    assert body["network"]["set_at"] == NOW and body["network"]["expires_at"] == "2026-12-09T19:00:00Z"
    assert body["location"]["value"] == "casa"
    clock.advance(hours=13)
    stale = paired_client.get("/api/v1/context").json()["network"]
    assert stale["value"] is None and stale["last_value"] == "casa" and stale["stale"] is True


def test_put_mode_sets_an_override_and_publishes_once(paired_client, clock, changed):
    until = "2026-12-09T09:00:00Z"
    r = paired_client.put("/api/v1/context/mode", json={"mode": "no-molestar", "until": until})
    assert r.status_code == 200
    body = r.json()
    assert body["capped"] is False
    assert body["mode"]["value"] == "no-molestar" and body["mode"]["source"] == "manual"
    assert body["mode"]["min_priority"] == "high"
    override = body["mode"]["override"]
    assert override["until"] == until and override["origin"] == "api" and override["set_at"] == NOW
    assert override["device"]["id"] == paired_client.device["id"]
    assert _wait(lambda: len(changed) == 1)
    assert changed[0].data == {
        "key": "mode",
        "old": None,
        "new": "no-molestar",
        "source": "manual",
        "origin": "api",
    }
    # the same mode again is not an effective change
    paired_client.put("/api/v1/context/mode", json={"mode": "no-molestar", "until": until})
    time.sleep(0.2)
    assert len(changed) == 1


def test_put_mode_without_until_uses_the_cap(paired_client):
    r = paired_client.put("/api/v1/context/mode", json={"mode": "casa"})
    assert r.status_code == 200
    assert r.json()["mode"]["override"]["until"] == "2026-12-09T19:00:00Z"
    assert r.json()["capped"] is False


def test_put_mode_beyond_the_cap_is_capped(paired_client):
    r = paired_client.put("/api/v1/context/mode", json={"mode": "casa", "until": "2026-12-20T00:00:00Z"})
    assert r.status_code == 200
    assert r.json()["capped"] is True
    assert r.json()["mode"]["override"]["until"] == "2026-12-09T19:00:00Z"


@pytest.mark.parametrize(
    "body, field, message",
    [
        (
            {"mode": "x"},
            "mode",
            "No conozco el modo «x». Modos: casa, trabajo, no-molestar.",
        ),
        (
            {"mode": "casa", "until": "2026-12-09T07:00:00Z"},
            "until",
            "«until» debe ser una hora futura.",
        ),
        (
            {"mode": "casa", "until": "2026-12-09T06:00:00+00:00"},
            "until",
            "«until» debe ser una hora futura.",
        ),
    ],
)
def test_put_mode_validation_errors(paired_client, body, field, message):
    r = paired_client.put("/api/v1/context/mode", json=body)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and err["message"] == message
    assert err["details"] == {"fields": {field: message}}


@pytest.mark.parametrize(
    "body",
    [{}, {"mode": 3}, {"mode": "casa", "until": "2026-12-10T00:00:00"}, {"mode": "casa", "extra": 1}],
)
def test_put_mode_rejects_malformed_bodies(paired_client, body):
    r = paired_client.put("/api/v1/context/mode", json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_put_mode_without_configured_modes(paired_client, app):
    (app.state.settings.rules_dir / "context.yml").write_text("ttl_hours: {location: 1}\n", encoding="utf-8")
    app.state.context_file.reload()
    r = paired_client.put("/api/v1/context/mode", json={"mode": "casa"})
    assert r.status_code == 422
    assert r.json()["error"]["details"] == {"fields": {"mode": "No hay modos configurados en context.yml."}}


def test_delete_mode_clears_the_override_and_is_idempotent(paired_client, changed):
    paired_client.put("/api/v1/context/mode", json={"mode": "casa"})
    r = paired_client.delete("/api/v1/context/mode")
    assert r.status_code == 200
    assert r.json()["mode"]["value"] is None and r.json()["mode"]["override"] is None
    assert _wait(lambda: len(changed) == 2)
    assert changed[1].data["new"] is None and changed[1].data["source"] == "manual"
    again = paired_client.delete("/api/v1/context/mode")
    assert again.status_code == 200
    time.sleep(0.2)
    assert len(changed) == 2


def test_an_expired_override_falls_back_to_the_auto_mode(paired_client, clock):
    paired_client.put("/api/v1/context/mode", json={"mode": "no-molestar", "until": "2026-12-09T08:00:00Z"})
    clock.advance(hours=2)
    body = paired_client.get("/api/v1/context").json()
    assert body["mode"]["value"] is None and body["mode"]["override"] is None


def test_a_revoked_device_keeps_its_name(paired_client, conn, clock):
    device, token = pair_device(paired_client, conn, clock, name="viejo")
    paired_client.put(
        "/api/v1/context/mode", json={"mode": "casa"}, headers={"Authorization": f"Bearer {token}"}
    )
    assert paired_client.delete(f"/api/v1/devices/{device['id']}").status_code == 204
    shown = paired_client.get("/api/v1/context").json()["mode"]["override"]["device"]
    assert shown == {"id": device["id"], "name": "viejo"}


@respx.mock
def test_a_mode_set_through_the_api_suppresses_a_default_notify_across_lifespan_cycles(app, clock):
    route = respx.post(app.state.settings.ntfy_url).mock(return_value=httpx.Response(200, json={"id": "n"}))
    headers = {"Tailscale-User-Login": LOGIN}
    with TestClient(app, base_url="https://testserver", headers=headers):
        pass  # first cycle closes the ntfy client; the second rebuilds the notifier
    with TestClient(app, base_url="https://testserver", headers=headers) as c:
        conn = db.connect(app.state.settings.db_path)
        try:
            _, token = pair_device(c, conn, clock)
        finally:
            conn.close()
        c.headers["Authorization"] = f"Bearer {token}"
        assert c.put("/api/v1/context/mode", json={"mode": "no-molestar"}).status_code == 200
        loop = app.state.ws_hub._loop
        sent = asyncio.run_coroutine_threadsafe(app.state.notifier.notify("t", "b", "default"), loop).result(
            5
        )
    assert sent == "" and not route.called
