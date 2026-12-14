"""POST /api/v1/events: a device posts an event onto the bus."""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Request

from app import auth
from app.api.deps import get_now, require_device
from app.api.errors import ApiError
from app.api.schemas import EventRequest
from app.bus import BusFull, Event

router = APIRouter(prefix="/api/v1/events", tags=["events"])

# Event types only the assistant itself may publish (the email connector); devices cannot forge them.
RESERVED_EVENT_PREFIXES = ("email.", "calendar.")
RESERVED_EVENT_TYPES = ("context.changed",)  # exact types (the rest of the context.* namespace is open)

BUS_FULL_MESSAGE = "El asistente está ocupado; inténtalo de nuevo."


@router.post("", status_code=202)
def post_event(
    body: EventRequest,
    request: Request,
    device: auth.Device = Depends(require_device),
    now: dt.datetime = Depends(get_now),
):
    prefix = next((p for p in RESERVED_EVENT_PREFIXES if body.type.startswith(p)), None)
    if prefix is not None:
        raise ApiError(
            422,
            "EVENT_TYPE_RESERVED",
            f"Los eventos «{prefix}*» solo los genera el asistente.",
            {"fields": {"type": "reservado"}},
        )
    if body.type in RESERVED_EVENT_TYPES:
        raise ApiError(
            422,
            "EVENT_TYPE_RESERVED",
            f"El evento «{body.type}» solo lo genera el asistente.",
            {"fields": {"type": "reservado"}},
        )
    event = Event(
        type=body.type,
        ts=(body.ts or now).astimezone(dt.UTC),
        device_id=device.id,  # from the token, never from the body
        data=body.data,
    )
    try:
        request.app.state.bus.publish_threadsafe(event)
    except BusFull:
        raise ApiError(503, "BUS_FULL", BUS_FULL_MESSAGE) from None
    return {"event": event.to_json()}
