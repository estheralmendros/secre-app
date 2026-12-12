"""Shared helpers for the calendar tests (specs/calendar/prd2.md section 8)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import respx

CLIENT_ID = "cid-S3cr3t-XYZ.apps.googleusercontent.com"
CLIENT_SECRET = "cs-S3cr3t-XYZ"
REFRESH_TOKEN = "rt-S3cr3t-XYZ"
ACCESS_TOKEN = "at-S3cr3t-XYZ"
TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS_RE = r"https://www\.googleapis\.com/calendar/v3/calendars/[^/]+/events(\?.*)?"


def google_item(**over: Any) -> dict[str, Any]:
    """An ``events.list`` item (a timed, accepted, busy event); ``over`` replaces top-level keys."""
    item: dict[str, Any] = {
        "id": "evt1",
        "status": "confirmed",
        "summary": "Reunion",
        "location": "Oficina",
        "start": {"dateTime": "2026-12-10T10:00:00+01:00", "timeZone": "Europe/Madrid"},
        "end": {"dateTime": "2026-12-10T11:00:00+01:00", "timeZone": "Europe/Madrid"},
        "organizer": {"email": "boss@example.com"},
        "attendees": [{"email": "me@example.com", "self": True, "responseStatus": "accepted"}],
        "htmlLink": "https://www.google.com/calendar/event?eid=abc",
    }
    item.update(over)
    return item


def write_config(path: Path, **over: Any) -> Path:
    """Write a valid ``calendar.yml`` (JSON is valid YAML) with distinctive fake secrets."""
    data: dict[str, Any] = {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "refresh_token": REFRESH_TOKEN,
        "calendar_ids": ["primary"],
        "working_hours": {"mon": "09:00-18:00", "tue": "09:00-18:00", "wed": "09:00-18:00"},
    }
    data.update(over)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def respx_google(
    router: respx.MockRouter,
    pages: list[list[dict[str, Any]]] | None = None,
    *,
    expires_in: int = 3600,
) -> tuple[respx.Route, respx.Route]:
    """Mount the token route and the events route; page ``i`` has ``nextPageToken='page<i+1>'`` unless last.

    Returns ``(token_route, events_route)``."""
    pages = pages if pages is not None else [[google_item()]]

    token = router.post(TOKEN_URL).respond(
        200, json={"access_token": ACCESS_TOKEN, "expires_in": expires_in, "token_type": "Bearer"}
    )

    def answer(request: httpx.Request) -> httpx.Response:
        wanted = request.url.params.get("pageToken")
        index = int(wanted.removeprefix("page")) if wanted else 0
        body: dict[str, Any] = {"items": pages[index]}
        if index + 1 < len(pages):
            body["nextPageToken"] = f"page{index + 1}"
        return httpx.Response(200, json=body)

    events = router.get(url__regex=EVENTS_RE).mock(side_effect=answer)
    return token, events
