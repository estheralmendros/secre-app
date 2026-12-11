"""GET /api/v1/devices and DELETE /api/v1/devices/{id}."""

from __future__ import annotations

import datetime as dt
import sqlite3

from fastapi import APIRouter, Depends, Request, Response

from app import auth
from app.api.deps import get_conn, get_now, require_device
from app.api.errors import not_found
from app.api.schemas import PathId

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])


@router.get("")
def list_devices(
    conn: sqlite3.Connection = Depends(get_conn), current: auth.Device = Depends(require_device)
):
    rows = conn.execute(
        "SELECT id, name, created_at, last_seen, revoked_at FROM devices ORDER BY id DESC"
    ).fetchall()
    return {
        "devices": [
            {
                "id": r[0],
                "name": r[1],
                "created_at": r[2],
                "last_seen": r[3],
                "revoked_at": r[4],
                "current": r[0] == current.id,
            }
            for r in rows
        ]
    }


@router.delete("/{device_id}", status_code=204)
def delete_device(
    device_id: PathId,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    now: dt.datetime = Depends(get_now),
) -> Response:
    # An already revoked device is fine (idempotent 204); only an unknown id is a 404.
    try:
        auth.revoke_device(
            conn,
            device_id,
            now,
            limiter=request.app.state.rate_limiter,
            hub=request.app.state.ws_hub,
            missing_ok=False,
        )
    except auth.UnknownDevice:
        raise not_found("Dispositivo") from None
    return Response(status_code=204)
