import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.errors import ApiError, envelope, install_handlers, not_found, validation


class Body(BaseModel):
    n: int


def make_app() -> FastAPI:
    app = FastAPI()
    install_handlers(app)

    @app.get("/api/boom")
    def boom():
        raise RuntimeError("secret detail")

    @app.get("/api/err")
    def err():
        raise ApiError(409, "CLASH", "Choque", {"a": 1}, headers={"X-Extra": "1"})

    @app.post("/api/body")
    def body(b: Body):
        return b

    @app.get("/api/nf")
    def nf():
        raise not_found("Dispositivo")

    @app.get("/api/val")
    def val():
        raise validation("Mal", "name")

    return app


@pytest.fixture
def c():
    return TestClient(make_app(), raise_server_exceptions=False)


def test_envelope_shape():
    assert envelope("X", "m") == {"error": {"code": "X", "message": "m", "details": {}}}


def test_api_error_maps_to_envelope_and_headers(c):
    r = c.get("/api/err")
    assert r.status_code == 409
    assert r.json() == {"error": {"code": "CLASH", "message": "Choque", "details": {"a": 1}}}
    assert r.headers["x-extra"] == "1"


def test_validation_error_is_422_with_fields(c):
    r = c.post("/api/body", json={"n": "x", "extra": 1})
    assert r.status_code == 422
    e = r.json()["error"]
    assert e["code"] == "VALIDATION_ERROR" and e["message"]
    assert "n" in e["details"]["fields"]


def test_helpers(c):
    assert c.get("/api/nf").json()["error"]["code"] == "NOT_FOUND"
    r = c.get("/api/val")
    assert r.status_code == 422 and r.json()["error"]["details"] == {"fields": {"name": "Mal"}}


def test_unknown_route_and_method_use_the_envelope(c):
    assert c.get("/nope").json()["error"]["code"] == "NOT_FOUND"
    r = c.post("/api/err")
    assert r.status_code == 405 and r.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


def test_uncaught_error_is_500_without_leaking(c):
    r = c.get("/api/boom")
    assert r.status_code == 500
    assert r.json() == envelope("INTERNAL_ERROR", "Error interno. Inténtalo de nuevo.")
    assert "secret" not in r.text
    assert r.headers["cache-control"] == "no-store"


def test_unmapped_http_errors_have_spanish_messages(paired_client):
    app = paired_client.app

    @app.get("/api/v1/_t400")
    def t400():
        raise StarletteHTTPException(400, "There was an error parsing the body")

    @app.get("/api/v1/_t418")
    def t418():
        raise StarletteHTTPException(418, "I am a teapot")

    for path, status in (("/api/v1/_t400", 400), ("/api/v1/_t418", 418)):
        r = paired_client.get(path)
        assert r.status_code == status
        message = r.json()["error"]["message"]
        assert "error parsing" not in message and "teapot" not in message
    assert paired_client.get("/api/v1/_t400").json()["error"]["code"] == "BAD_REQUEST"
