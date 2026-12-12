"""Google Calendar client (specs/calendar/prd2.md section 1): the only module that talks to Google.

Secrets (client secret, refresh token, access token) are never put in exception messages or logs.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar
from urllib.parse import quote

import httpx

from app.agenda.config import CalendarConfig
from app.timeutil import iso_utc

log = logging.getLogger(__name__)

TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events"
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
PAGE_SIZE = 250
MAX_PAGES = 20  # 5000 events per calendar and window: far above real use
TOKEN_MARGIN_S = 60  # refresh this long before the access token expires
FIELDS = (
    "nextPageToken,items(id,status,summary,location,start,end,transparency,eventType,"
    "attendees(email,self,responseStatus,resource),organizer(email,self),htmlLink)"
)
_AUTH_ERRORS = ("invalid_grant", "invalid_client", "unauthorized_client")
_RATE_REASONS = ("rateLimitExceeded", "userRateLimitExceeded")


class CalendarError(Exception):
    """str() is a short English message with no secret, e.g. 'http 503 on events.list (primary)'."""

    kind: ClassVar[str] = "api"


class CalendarAuthError(CalendarError):
    kind = "auth"  # needs calendar-auth again


class CalendarTransientError(CalendarError):
    kind = "transient"  # network, 5xx, 429, rate limits


class CalendarApiError(CalendarError):
    kind = "api"  # anything else (404, 403, bad JSON)


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _error_reason(body: Any) -> str | None:
    """``error.errors[0].reason`` of a Google error body, if well formed."""
    try:
        reason = body["error"]["errors"][0]["reason"]
    except (KeyError, IndexError, TypeError):
        return None
    return reason if isinstance(reason, str) else None


@dataclass
class _Token:
    value: str = field(repr=False)
    expires_at: dt.datetime


class GoogleCalendarClient:
    def __init__(
        self, config: CalendarConfig, http: httpx.AsyncClient, clock: Callable[[], dt.datetime]
    ) -> None:
        self._config = config
        self._http = http
        self._clock = clock
        self._token: _Token | None = None

    def __repr__(self) -> str:
        return "GoogleCalendarClient()"

    async def _send(self, send: Callable[[], Any]) -> httpx.Response:
        try:
            return await send()
        except httpx.RequestError as exc:
            raise CalendarTransientError(f"network: {type(exc).__name__}") from None

    async def _refresh(self) -> str:
        c = self._config
        response = await self._send(
            lambda: self._http.post(
                TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "client_id": c.client_id,
                    "client_secret": c.client_secret,
                    "refresh_token": c.refresh_token,
                },
            ),
        )
        status = response.status_code
        body = _json(response)
        if status == 429 or status >= 500:
            raise CalendarTransientError(f"http {status} on token")
        if status != 200:
            error = body.get("error") if isinstance(body, dict) else None
            if status in (400, 401) and error in _AUTH_ERRORS:
                raise CalendarAuthError(f"token refresh rejected: {error}")
            raise CalendarApiError(f"token refresh failed: http {status}")
        token = body.get("access_token") if isinstance(body, dict) else None
        expires = body.get("expires_in") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise CalendarApiError("bad response from token")
        if isinstance(expires, bool) or not isinstance(expires, int | float):
            expires = 3600
        self._token = _Token(token, self._clock() + dt.timedelta(seconds=expires - TOKEN_MARGIN_S))
        return token

    async def _access_token(self) -> str:
        if self._token is not None and self._clock() < self._token.expires_at:
            return self._token.value
        return await self._refresh()

    async def _get_page(self, calendar_id: str, params: dict[str, str]) -> dict[str, Any]:
        url = EVENTS_URL.format(calendar_id=quote(calendar_id, safe=""))
        for attempt in (1, 2):
            token = await self._access_token()
            response = await self._send(
                lambda token=token: self._http.get(
                    url, params=params, headers={"Authorization": f"Bearer {token}"}
                ),
            )
            if response.status_code == 401:
                self._token = None
                if attempt == 2:
                    raise CalendarAuthError("http 401 on events.list after a token refresh")
                continue
            break
        status = response.status_code
        body = _json(response)
        where = f"events.list ({calendar_id})"
        if status == 429 or status >= 500:
            raise CalendarTransientError(f"http {status} on {where}")
        if status == 403:
            reason = _error_reason(body)
            if reason in _RATE_REASONS:
                raise CalendarTransientError(f"http 403 on {where}")
            if reason is not None and not (reason.isalnum() and len(reason) <= 64):
                reason = None  # never copy unchecked text from Google into messages, logs or alerts
            raise CalendarApiError(f"http 403 {reason} on {where}" if reason else f"http 403 on {where}")
        if status == 404:
            raise CalendarApiError(f"calendar not found: {calendar_id}")
        if status != 200:
            raise CalendarApiError(f"http {status} on {where}")
        if not isinstance(body, dict) or not isinstance(body.get("items"), list):
            raise CalendarApiError(f"bad response from {where}")
        return body

    async def list_events(
        self, calendar_id: str, time_min: dt.datetime, time_max: dt.datetime
    ) -> list[dict[str, Any]]:
        """Every item of the window, all pages concatenated, in Google's order."""
        params = {
            "timeMin": iso_utc(time_min),
            "timeMax": iso_utc(time_max),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": str(PAGE_SIZE),
            "showDeleted": "false",
            "fields": FIELDS,
        }
        items: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            body = await self._get_page(calendar_id, params)
            items.extend(body["items"])
            page_token = body.get("nextPageToken")
            if not page_token:
                return items
            params = {**params, "pageToken": str(page_token)}
        raise CalendarApiError(f"too many events in calendar {calendar_id}")
