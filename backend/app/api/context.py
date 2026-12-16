"""GET /api/v1/context, PUT and DELETE /api/v1/context/mode (specs/phone-signals/prd2.md section 3)."""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import AwareDatetime, Field

from app import auth
from app.api.deps import get_conn, get_now, require_device
from app.api.errors import ApiError
from app.api.schemas import Strict
from app.context import state
from app.context.service import ContextService
from app.context.state import ContextSnapshot, KeyState, StateRow
from app.timeutil import iso_utc

router = APIRouter(prefix="/api/v1/context", tags=["context"])

_API_ORIGIN = "api"


class ModeRequest(Strict):
    mode: str = Field(max_length=64)
    until: AwareDatetime | None = None


def _ts(value: dt.datetime | None) -> str | None:
    return None if value is None else iso_utc(value)


def _device(names: dict[int, str], device_id: int | None) -> dict[str, Any] | None:
    if device_id is None:
        return None
    return {"id": device_id, "name": names.get(device_id)}


def _key(ks: KeyState, names: dict[int, str]) -> dict[str, Any]:
    return {
        "value": ks.value,
        "last_value": ks.last_value,
        "stale": ks.stale,
        "set_at": _ts(ks.set_at),
        "expires_at": _ts(ks.expires_at),
        "origin": ks.origin,
        "device": _device(names, ks.device_id),
    }


def _row(row: StateRow | None, names: dict[int, str], *, until: bool) -> dict[str, Any] | None:
    if row is None:
        return None
    out: dict[str, Any] = {"value": row.value, "set_at": _ts(row.set_at)}
    if until:
        out["until"] = _ts(row.expires_at)
    out["origin"] = row.origin
    out["device"] = _device(names, row.device_id)
    return out


def _device_names(conn: sqlite3.Connection, snap: ContextSnapshot) -> dict[int, str]:
    ids = {
        i
        for i in (
            snap.location.device_id,
            snap.network.device_id,
            snap.mode.auto.device_id if snap.mode.auto else None,
            snap.mode.override.device_id if snap.mode.override else None,
        )
        if i is not None
    }
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT id, name FROM devices WHERE id IN ({marks})", sorted(ids)).fetchall()
    return {r[0]: r[1] for r in rows}


def _body(request: Request, conn: sqlite3.Connection, now: dt.datetime) -> dict[str, Any]:
    snap = _service(request).snapshot(now)
    names = _device_names(conn, snap)
    mode = snap.mode
    config_file = request.app.state.context_file
    config = config_file.current
    status = config_file.status
    return {
        "mode": {
            "value": mode.value,
            "source": mode.source,
            "min_priority": mode.min_priority,
            "override": _row(mode.override, names, until=True),
            "auto": _row(mode.auto, names, until=False),
        },
        "location": _key(snap.location, names),
        "network": _key(snap.network, names),
        "modes": [
            {"id": m.id, "min_priority": m.min_priority, "aliases": list(m.aliases)}
            for m in config.modes.values()
        ],
        "networks": [
            {"ssid": n.ssid, "name": n.name, "location": n.location}
            for n in config_file.current.networks.values()
        ],
        "places": sorted(config.places),
        "override_max_hours": int(config.override_max.total_seconds() // 3600),
        "config": {
            "file": status.file,
            "present": status.present,
            "error": status.error,
            "line": status.line,
            "loaded_at": _ts(status.loaded_at),
        },
    }


def _service(request: Request) -> ContextService:
    return request.app.state.services["context"]


def _field_error(field: str, message: str) -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", message, {"fields": {field: message}})


@router.get("")
def get_context(
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    now: dt.datetime = Depends(get_now),
    _auth: auth.Device = Depends(require_device),
):
    return _body(request, conn, now)


@router.put("/mode")
def put_mode(
    body: ModeRequest,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    now: dt.datetime = Depends(get_now),
    device: auth.Device = Depends(require_device),
):
    service = _service(request)
    config = request.app.state.context_file.current
    if not config.modes:
        raise _field_error("mode", "No hay modos configurados en context.yml.")
    if body.mode not in config.modes:
        known = ", ".join(config.modes)
        raise _field_error("mode", f"No conozco el modo «{body.mode}». Modos: {known}.")
    until = None if body.until is None else body.until.astimezone(dt.UTC)
    if until is not None and until <= now:
        raise _field_error("until", "«until» debe ser una hora futura.")
    outcome: dict[str, bool] = {"capped": False}

    def plan(_rows):
        writes, _until, outcome["capped"] = state.plan_manual_mode(body.mode, until, config, now)
        return writes

    try:
        changes = service.apply_sync(
            conn, plan, now, device_id=device.id, origin=_API_ORIGIN, source="manual"
        )
    except state.ContextError as exc:  # the config changed between the checks above and the plan
        raise _field_error("mode", str(exc)) from None
    service.publish_changes(changes, "manual", _API_ORIGIN, threadsafe=True)
    return {**_body(request, conn, now), "capped": outcome["capped"]}


@router.delete("/mode")
def delete_mode(
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
    now: dt.datetime = Depends(get_now),
    device: auth.Device = Depends(require_device),
):
    service = _service(request)
    changes = service.apply_sync(
        conn,
        lambda rows: state.plan_clear_override(rows, now),
        now,
        device_id=device.id,
        origin=_API_ORIGIN,
        source="manual",
    )
    service.publish_changes(changes, "manual", _API_ORIGIN, threadsafe=True)
    return _body(request, conn, now)
