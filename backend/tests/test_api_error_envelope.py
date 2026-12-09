"""Every error response of the API uses the envelope: English ``code``, Spanish ``message``.

The 500 INTERNAL_ERROR envelope is covered in test_errors.py."""

import re

from app import auth
from app.bus import BusFull

SPANISH = {
    "UNAUTHORIZED": "Token de dispositivo no válido o revocado.",
    "FORBIDDEN_IDENTITY": "Acceso no permitido para esta identidad de Tailscale.",
    "NOT_FOUND": None,  # "<algo> no encontrado" / "No encontrado"
    "METHOD_NOT_ALLOWED": "Método no permitido",
    "VALIDATION_ERROR": "Datos no válidos",
    "RATE_LIMITED": "Demasiadas peticiones. Inténtalo de nuevo en unos segundos.",
    "BUS_FULL": "El asistente está ocupado; inténtalo de nuevo.",
    "PAIR_CODE_INVALID": "Código de emparejamiento no válido o caducado.",
    "BODY_TOO_LARGE": "La petición supera el tamaño máximo permitido",
}


def assert_envelope(response, status, code):
    assert response.status_code == status, response.text
    body = response.json()
    assert list(body) == ["error"]
    err = body["error"]
    assert set(err) == {"code", "message", "details"}
    assert err["code"] == code and re.fullmatch(r"[A-Z][A-Z_]+", code)
    assert isinstance(err["details"], dict)
    if SPANISH[code] is None:
        assert "no encontrado" in err["message"].lower()
    else:
        assert err["message"] == SPANISH[code]


def test_error_responses_use_the_envelope(paired_client, app, monkeypatch):
    c = paired_client
    assert_envelope(
        c.get("/api/v1/devices", headers={"Authorization": "Bearer ast_nope"}), 401, "UNAUTHORIZED"
    )
    assert_envelope(c.get("/api/v1/devices", headers={"Tailscale-User-Login": ""}), 403, "FORBIDDEN_IDENTITY")
    assert_envelope(c.delete("/api/v1/devices/999"), 404, "NOT_FOUND")
    assert_envelope(c.get("/api/v1/nope"), 404, "NOT_FOUND")
    assert_envelope(c.patch("/api/v1/devices"), 405, "METHOD_NOT_ALLOWED")
    assert_envelope(c.post("/api/v1/events", json={"type": "Bad"}), 422, "VALIDATION_ERROR")
    assert_envelope(c.put("/api/v1/lists/Bad", json={"values": []}), 422, "VALIDATION_ERROR")
    assert_envelope(c.delete(f"/api/v1/devices/{10**30}"), 422, "VALIDATION_ERROR")
    assert_envelope(c.post("/api/v1/auth/pair", json={"code": "AAAA-AAAA"}), 400, "PAIR_CODE_INVALID")
    assert_envelope(
        c.post("/api/v1/events", content=b"x" * (300 * 1024), headers={"Content-Type": "application/json"}),
        413,
        "BODY_TOO_LARGE",
    )

    def full(event):
        raise BusFull("full")

    monkeypatch.setattr(app.state.bus, "publish", full)
    assert_envelope(c.post("/api/v1/events", json={"type": "foo.bar"}), 503, "BUS_FULL")

    app.state.rate_limiter = auth.RateLimiter(60, 1)
    c.get("/api/v1/lists")
    assert_envelope(c.get("/api/v1/lists"), 429, "RATE_LIMITED")
