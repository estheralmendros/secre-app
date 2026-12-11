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
RESERVED_EVENT_PREFIXES = ("email.",)

BUS_FULL_MESSAGE = "El asistente está ocupado; inténtalo de nuevo."


@router.post("", status_code=202)
def post_event(
    body: EventRequest,
    request: Request,
    device: auth.Device = Depends(require_device),
    now: dt.datetime = Depends(get_now),
):
    if body.type.startswith(RESERVED_EVENT_PREFIXES):
        raise ApiError(
            422,
            "EVENT_TYPE_RESERVED",
            "Los eventos «email.*» solo los genera el asistente.",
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
