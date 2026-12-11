"""ApiError + exception handlers mapping everything to the error envelope.

Envelope: ``{"error": {"code": "...", "message": "<Spanish>", "details": {...}}}``. Codes are English."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers


def not_found(what: str = "Recurso") -> ApiError:
    return ApiError(404, "NOT_FOUND", f"{what} no encontrado")


def validation(message: str, field: str | None = None) -> ApiError:
    details = {"fields": {field: message}} if field else {}
    return ApiError(422, "VALIDATION_ERROR", message, details)


def envelope(code: str, message: str, details: dict | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return JSONResponse(
            envelope(exc.code, exc.message, exc.details), status_code=exc.status, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        fields = {}
        for err in exc.errors():
            loc = [str(p) for p in err.get("loc", []) if p not in ("body", "query", "path", "form")]
            fields[".".join(loc) or "_"] = err.get("msg", "inválido")
        return JSONResponse(
            envelope("VALIDATION_ERROR", "Datos no válidos", {"fields": fields}), status_code=422
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        codes = {
            400: ("BAD_REQUEST", "Petición no válida"),
            404: ("NOT_FOUND", "No encontrado"),
            405: ("METHOD_NOT_ALLOWED", "Método no permitido"),
            413: ("BODY_TOO_LARGE", "La petición supera el tamaño máximo permitido"),
        }
        code, msg = codes.get(exc.status_code, ("HTTP_ERROR", "Error en la petición"))
        # keep the exception's headers (e.g. Allow on a 405)
        return JSONResponse(envelope(code, msg), status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        # Runs in Starlette's outermost ServerErrorMiddleware, past the other middlewares.
        # Starlette re-raises the exception afterwards (uvicorn logs it too).
        log.error("unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
        return JSONResponse(
            envelope("INTERNAL_ERROR", "Error interno. Inténtalo de nuevo."),
            status_code=500,
            headers={"Cache-Control": "no-store"},
        )
