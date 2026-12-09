"""POST /api/v1/auth/pair: a device exchanges a pairing code for its token."""

from __future__ import annotations

import datetime as dt
import math
import sqlite3

from fastapi import APIRouter, Depends, Request

from app import auth
from app.api.deps import get_conn, get_now
from app.api.errors import ApiError, validation
from app.api.schemas import PairRequest, PairResponse

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

INVALID_MESSAGE = "Código de emparejamiento no válido o caducado."
NAME_TAKEN_MESSAGE = "Ya hay un dispositivo activo con ese nombre."
LOCKED_MESSAGE = "Demasiados intentos. Genera un código nuevo dentro de 15 minutos."


@router.post("/pair", status_code=201, response_model=PairResponse)
def pair(
    body: PairRequest,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    now: dt.datetime = Depends(get_now),
):
    lockout: auth.PairLockout = request.app.state.pair_lockout
    try:
        lockout.check(now)
    except auth.PairLocked as e:
        raise ApiError(
            429, "PAIR_LOCKED", LOCKED_MESSAGE, headers={"Retry-After": str(math.ceil(e.retry_after))}
        ) from None
    try:
        device, token = auth.redeem_pairing_code(conn, body.code, body.device_name, now)
    except auth.PairingCodeInvalid:
        if lockout.record_failure(now):
            auth.invalidate_pairing_codes(conn, now)
        raise ApiError(400, "PAIR_CODE_INVALID", INVALID_MESSAGE) from None
    except auth.DeviceNameTaken:
        raise ApiError(409, "DEVICE_NAME_TAKEN", NAME_TAKEN_MESSAGE) from None
    except auth.InvalidDeviceName:
        raise validation("El nombre debe tener entre 1 y 64 caracteres.", "device_name") from None
    return {"device": device.pairing_json(), "token": token}
