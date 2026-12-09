"""POST /api/v1/auth/pair: contract and acceptance criteria."""

import datetime as dt
import logging

import pytest

from app import auth

PAIR = "/api/v1/auth/pair"


def code_for(conn, clock, name="pixel-8"):
    return auth.create_pairing_code(conn, name, clock())


def test_pair_returns_201_with_device_and_token(client, conn, clock):
    r = client.post(PAIR, json={"code": code_for(conn, clock)})
    assert r.status_code == 201
    body = r.json()
    assert body["device"] == {"id": 1, "name": "pixel-8", "created_at": "2026-12-09T07:00:00Z"}
    assert body["token"].startswith("ast_") and len(body["token"]) == 47
    assert auth.lookup_token(conn, body["token"]).id == 1


def test_the_token_works_on_the_api(client, conn, clock):
    token = client.post(PAIR, json={"code": code_for(conn, clock)}).json()["token"]
    assert client.get("/api/v1/devices", headers={"Authorization": f"Bearer {token}"}).status_code != 401


def test_body_device_name_wins(client, conn, clock):
    r = client.post(PAIR, json={"code": code_for(conn, clock, "cli-name"), "device_name": "body-name"})
    assert r.json()["device"]["name"] == "body-name"


def test_code_in_lowercase_without_dash_is_accepted(client, conn, clock):
    code = code_for(conn, clock)
    assert client.post(PAIR, json={"code": code.lower().replace("-", "")}).status_code == 201


def test_a_code_works_once(client, conn, clock):
    code = code_for(conn, clock)
    assert client.post(PAIR, json={"code": code}).status_code == 201
    r = client.post(PAIR, json={"code": code})
    assert r.status_code == 400
    err = r.json()["error"]
    assert err["code"] == "PAIR_CODE_INVALID"
    assert err["message"] == "Código de emparejamiento no válido o caducado."


def test_a_code_expires_after_five_minutes(client, conn, clock):
    code = code_for(conn, clock)
    clock.advance(minutes=5)
    assert client.post(PAIR, json={"code": code}).status_code == 400


def test_a_code_valid_until_just_before_five_minutes(client, conn, clock):
    code = code_for(conn, clock)
    clock.advance(minutes=4, seconds=59)
    assert client.post(PAIR, json={"code": code}).status_code == 201


def test_sixth_wrong_code_is_429_and_a_valid_code_is_dead(client, conn, clock, caplog):
    valid = code_for(conn, clock)
    with caplog.at_level(logging.WARNING, logger="app.auth"):
        for i in range(5):
            r = client.post(PAIR, json={"code": f"ZZZZ-{i}ZZZ"})
            assert r.status_code == 400
            clock.advance(minutes=1)
    assert len([r for r in caplog.records if "invalid code" in r.message]) == 5
    r = client.post(PAIR, json={"code": "ZZZZ-9ZZZ"})
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "PAIR_LOCKED"
    assert r.json()["error"]["message"] == "Demasiados intentos. Genera un código nuevo dentro de 15 minutos."
    assert int(r.headers["retry-after"]) > 0
    assert client.post(PAIR, json={"code": valid}).status_code == 429
    # the codes were invalidated in the DB, so even after the lock expires the code stays dead
    assert conn.execute("SELECT invalidated_at FROM pairing_codes").fetchone()[0] is not None
    clock.advance(minutes=15)
    assert client.post(PAIR, json={"code": valid}).status_code == 400


def test_lockout_ends_after_fifteen_minutes_and_a_new_code_works(client, conn, clock):
    for _ in range(5):
        client.post(PAIR, json={"code": "ZZZZ-ZZZZ"})
    assert client.post(PAIR, json={"code": "ZZZZ-ZZZZ"}).status_code == 429
    clock.advance(minutes=15)
    assert client.post(PAIR, json={"code": code_for(conn, clock)}).status_code == 201


def test_name_clash_is_409_then_the_same_code_works_with_another_name(client, conn, clock):
    client.post(PAIR, json={"code": code_for(conn, clock, "pixel-8")})
    code = code_for(conn, clock, "tablet")
    r = client.post(PAIR, json={"code": code, "device_name": "pixel-8"})
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "DEVICE_NAME_TAKEN"
    assert err["message"] == "Ya hay un dispositivo activo con ese nombre."
    clock.advance(minutes=1)
    r = client.post(PAIR, json={"code": code, "device_name": "pixel-9"})
    assert r.status_code == 201 and r.json()["device"]["name"] == "pixel-9"


def test_five_409s_do_not_trigger_the_lockout(client, conn, clock):
    client.post(PAIR, json={"code": code_for(conn, clock, "pixel-8")})
    code = code_for(conn, clock, "tablet")
    for _ in range(6):
        assert client.post(PAIR, json={"code": code, "device_name": "pixel-8"}).status_code == 409
    assert client.post(PAIR, json={"code": code, "device_name": "ok"}).status_code == 201


def test_a_409_does_not_reset_the_failure_count(client, conn, clock):
    client.post(PAIR, json={"code": code_for(conn, clock, "pixel-8")})
    code = code_for(conn, clock, "tablet")
    for _ in range(4):
        client.post(PAIR, json={"code": "ZZZZ-ZZZZ"})
    client.post(PAIR, json={"code": code, "device_name": "pixel-8"})  # 409
    client.post(PAIR, json={"code": "ZZZZ-ZZZZ"})  # 5th failure
    assert client.post(PAIR, json={"code": "ZZZZ-ZZZZ"}).status_code == 429


def test_old_failures_age_out_of_the_window(client, clock):
    for _ in range(4):
        client.post(PAIR, json={"code": "ZZZZ-ZZZZ"})
    clock.advance(minutes=16)
    assert client.post(PAIR, json={"code": "ZZZZ-ZZZZ"}).status_code == 400
    assert client.post(PAIR, json={"code": "ZZZZ-ZZZZ"}).status_code == 400


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"code": 5},
        {"code": "AAAA-AAAA", "device_name": ""},
        {"code": "AAAA-AAAA", "device_name": "x" * 65},
        {"code": "AAAA-AAAA", "extra": 1},
        {"code": "A" * 65},
    ],
)
def test_invalid_bodies_are_422_envelopes(client, body):
    r = client.post(PAIR, json=body)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_blank_device_name_is_422_and_keeps_the_code(client, conn, clock):
    code = code_for(conn, clock)
    r = client.post(PAIR, json={"code": code, "device_name": "   "})
    assert r.status_code == 422
    assert client.post(PAIR, json={"code": code}).status_code == 201


def test_pair_does_not_need_a_token_but_needs_the_identity(app, conn, clock):
    from fastapi.testclient import TestClient

    code = code_for(conn, clock)
    with TestClient(app) as c:
        assert c.post(PAIR, json={"code": code}).status_code == 403


def test_expired_failure_window_helper_uses_the_injected_clock(client, clock):
    assert clock() == dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)
    assert client.post(PAIR, json={"code": "AAAA-AAAA"}).status_code == 400
