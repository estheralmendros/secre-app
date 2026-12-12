import asyncio
import datetime as dt
import logging
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from app.agenda import google
from app.agenda.config import load_calendar_config
from app.agenda.google import (
    CalendarApiError,
    CalendarAuthError,
    CalendarError,
    CalendarTransientError,
    GoogleCalendarClient,
)
from tests.agenda_fixtures import (
    ACCESS_TOKEN,
    CLIENT_SECRET,
    EVENTS_RE,
    REFRESH_TOKEN,
    TOKEN_URL,
    google_item,
    respx_google,
    write_config,
)
from tests.conftest import FakeClock

T0 = dt.datetime(2026, 12, 9, 0, 0, tzinfo=dt.UTC)
T1 = T0 + dt.timedelta(days=30)


@pytest.fixture
def config(tmp_path):
    return load_calendar_config(write_config(tmp_path / "calendar.yml"))


@pytest.fixture
def clock():
    return FakeClock()


def run(config, clock, _unused=None, calendar_id="primary"):
    """Build a client inside a running loop and list the window once."""

    async def go():
        async with httpx.AsyncClient() as http:
            client = GoogleCalendarClient(config, http, clock)
            return await client.list_events(calendar_id, T0, T1)

    return asyncio.run(go())


def test_first_call_refreshes_once_and_second_reuses_token(config, clock):
    async def go():
        async with httpx.AsyncClient() as http:
            client = GoogleCalendarClient(config, http, clock)
            await client.list_events("primary", T0, T1)
            clock.advance(minutes=30)
            await client.list_events("primary", T0, T1)
            clock.advance(minutes=30)  # 60 min total > 3600 - 60
            await client.list_events("primary", T0, T1)

    with respx.mock(assert_all_called=False) as router:
        token, events = respx_google(router)
        asyncio.run(go())
    assert token.call_count == 2 and events.call_count == 3
    form = parse_qs(token.calls[0].request.content.decode())
    assert form == {
        "grant_type": ["refresh_token"],
        "client_id": [config.client_id],
        "client_secret": [CLIENT_SECRET],
        "refresh_token": [REFRESH_TOKEN],
    }
    assert events.calls[0].request.headers["Authorization"] == f"Bearer {ACCESS_TOKEN}"


def test_refresh_happens_at_expiry_minus_margin(config, clock):
    async def go():
        async with httpx.AsyncClient() as http:
            client = GoogleCalendarClient(config, http, clock)
            await client.list_events("primary", T0, T1)
            clock.advance(seconds=3600 - 61)
            await client.list_events("primary", T0, T1)
            clock.advance(seconds=2)
            await client.list_events("primary", T0, T1)

    with respx.mock() as router:
        token, _ = respx_google(router)
        asyncio.run(go())
    assert token.call_count == 2


def test_three_pages_are_concatenated_with_page_tokens_and_query(config, clock):
    pages = [[google_item(id="a")], [google_item(id="b")], [google_item(id="c")]]
    with respx.mock() as router:
        _, events = respx_google(router, pages)
        items = run(config, clock, None)
    assert [i["id"] for i in items] == ["a", "b", "c"]
    queries = [parse_qs(c.request.url.query.decode()) for c in events.calls]
    assert [q.get("pageToken") for q in queries] == [None, ["page1"], ["page2"]]
    q = queries[0]
    assert q["singleEvents"] == ["true"] and q["orderBy"] == ["startTime"]
    assert q["showDeleted"] == ["false"] and q["maxResults"] == ["250"]
    assert q["timeMin"] == ["2026-12-09T00:00:00Z"] and q["timeMax"] == ["2027-01-08T00:00:00Z"]
    assert q["fields"] == [google.FIELDS]


def test_calendar_id_is_url_encoded(config, clock):
    cid = "es.spain#holiday@group.v.calendar.google.com"
    with respx.mock() as router:
        _, events = respx_google(router)
        run(config, clock, None, calendar_id=cid)
    path = events.calls[0].request.url.raw_path.decode().split("?")[0]
    assert path == "/calendar/v3/calendars/es.spain%23holiday%40group.v.calendar.google.com/events"


def _token_resp(status, body):
    return httpx.Response(status, text=body) if isinstance(body, str) else httpx.Response(status, json=body)


@pytest.mark.parametrize(
    ("status", "body", "cls", "message"),
    [
        (
            400,
            {"error": "invalid_grant", "error_description": "Token revoked"},
            CalendarAuthError,
            "token refresh rejected: invalid_grant",
        ),
        (401, {"error": "invalid_client"}, CalendarAuthError, "token refresh rejected: invalid_client"),
        (
            400,
            {"error": "unauthorized_client"},
            CalendarAuthError,
            "token refresh rejected: unauthorized_client",
        ),
        (400, {"error": "invalid_request"}, CalendarApiError, "token refresh failed: http 400"),
        (403, {"error": "x"}, CalendarApiError, "token refresh failed: http 403"),
        (400, "not json", CalendarApiError, "token refresh failed: http 400"),
        (503, {}, CalendarTransientError, "http 503 on token"),
        (429, {}, CalendarTransientError, "http 429 on token"),
        (200, {"expires_in": 3600}, CalendarApiError, "bad response from token"),
        (200, "not json", CalendarApiError, "bad response from token"),
    ],
)
def test_token_endpoint_classification(config, clock, status, body, cls, message):
    with respx.mock() as router:
        router.post(TOKEN_URL).mock(return_value=_token_resp(status, body))
        with pytest.raises(cls) as exc:
            run(config, clock, None)
    assert type(exc.value) is cls
    assert message in str(exc.value)
    assert "Token revoked" not in str(exc.value)


def forbidden(reason):
    return {"error": {"code": 403, "errors": [{"reason": reason, "message": "secret words"}]}}


@pytest.mark.parametrize(
    ("status", "body", "cls", "message"),
    [
        (503, {}, CalendarTransientError, "http 503 on events.list (primary)"),
        (500, {}, CalendarTransientError, "http 500 on events.list (primary)"),
        (429, {}, CalendarTransientError, "http 429 on events.list (primary)"),
        (403, forbidden("rateLimitExceeded"), CalendarTransientError, "http 403 on events.list (primary)"),
        (
            403,
            forbidden("userRateLimitExceeded"),
            CalendarTransientError,
            "http 403 on events.list (primary)",
        ),
        (404, {}, CalendarApiError, "calendar not found: primary"),
        (
            403,
            forbidden("accessNotConfigured"),
            CalendarApiError,
            "http 403 accessNotConfigured on events.list (primary)",
        ),
        (403, "<html>", CalendarApiError, "http 403 on events.list (primary)"),
        (403, forbidden("bad reason\nwith <junk>"), CalendarApiError, "http 403 on events.list (primary)"),
        (403, forbidden("x" * 65), CalendarApiError, "http 403 on events.list (primary)"),
        (400, {}, CalendarApiError, "http 400 on events.list (primary)"),
        (200, "not json", CalendarApiError, "bad response from events.list (primary)"),
        (200, {"items": "nope"}, CalendarApiError, "bad response from events.list (primary)"),
        (200, [1], CalendarApiError, "bad response from events.list (primary)"),
    ],
)
def test_events_classification(config, clock, status, body, cls, message):
    with respx.mock() as router:
        respx_google(router)
        router.get(url__regex=EVENTS_RE).mock(return_value=_token_resp(status, body))
        with pytest.raises(cls) as exc:
            run(config, clock, None)
    assert type(exc.value) is cls
    assert str(exc.value) == message
    assert "secret words" not in str(exc.value)


def test_transport_errors_are_transient_with_class_name_only(config, clock):
    with respx.mock() as router:
        router.post(TOKEN_URL).mock(side_effect=httpx.ConnectTimeout("boom secret-host"))
        with pytest.raises(CalendarTransientError) as exc:
            run(config, clock, None)
    assert str(exc.value) == "network: ConnectTimeout"
    with respx.mock() as router:
        respx_google(router)
        router.get(url__regex=EVENTS_RE).mock(side_effect=httpx.ReadTimeout("boom"))
        with pytest.raises(CalendarTransientError) as exc:
            run(config, clock, None)
    assert str(exc.value) == "network: ReadTimeout"


@pytest.mark.parametrize("exc", [httpx.DecodingError("zlib secret"), httpx.TooManyRedirects("loop")])
def test_other_request_errors_are_transient(config, clock, exc):
    with respx.mock() as router:
        respx_google(router)
        router.get(url__regex=EVENTS_RE).mock(side_effect=exc)
        with pytest.raises(CalendarTransientError) as err:
            run(config, clock, None)
    assert str(err.value) == f"network: {type(exc).__name__}"


def test_401_then_200_refreshes_and_retries_once(config, clock):
    with respx.mock() as router:
        token, events = respx_google(router)
        ok = events.side_effect
        answers = iter([httpx.Response(401, json={})])
        events.side_effect = lambda req: next(answers, None) or ok(req)
        items = run(config, clock, None)
    assert len(items) == 1
    assert token.call_count == 2 and events.call_count == 2


def test_401_twice_is_an_auth_error(config, clock):
    with respx.mock() as router:
        token, events = respx_google(router)
        events.side_effect = None
        events.mock(return_value=httpx.Response(401, json={}))
        with pytest.raises(CalendarAuthError) as exc:
            run(config, clock, None)
    assert str(exc.value) == "http 401 on events.list after a token refresh"
    assert token.call_count == 2 and events.call_count == 2


def test_too_many_pages(config, clock):
    with respx.mock() as router:
        _, events = respx_google(router)
        events.side_effect = None
        events.mock(return_value=httpx.Response(200, json={"items": [], "nextPageToken": "again"}))
        with pytest.raises(CalendarApiError) as exc:
            run(config, clock, None)
    assert str(exc.value) == "too many events in calendar primary"
    assert events.call_count == google.MAX_PAGES


def test_error_classes_have_kinds():
    assert (CalendarError.kind, CalendarAuthError.kind) == ("api", "auth")
    assert (CalendarTransientError.kind, CalendarApiError.kind) == ("transient", "api")
    assert issubclass(CalendarAuthError, CalendarError)


def test_no_secret_in_messages_logs_or_repr(config, clock, caplog):
    caplog.set_level(logging.DEBUG)
    messages = []
    with respx.mock() as router:
        respx_google(router)
        client_holder = {}

        async def go():
            async with httpx.AsyncClient() as http:
                client = GoogleCalendarClient(config, http, clock)
                client_holder["c"] = client
                await client.list_events("primary", T0, T1)
                router.get(url__regex=EVENTS_RE).mock(return_value=httpx.Response(503, json={}))
                try:
                    await client.list_events("primary", T0, T1)
                except CalendarError as exc:
                    messages.append(str(exc))

        asyncio.run(go())
    assert messages
    logs = [r.getMessage() for r in caplog.records]
    text = "\n".join(messages + logs) + repr(client_holder["c"]) + repr(vars(client_holder["c"]))
    for secret in (CLIENT_SECRET, REFRESH_TOKEN):
        assert secret not in text
    assert ACCESS_TOKEN not in "\n".join(messages + logs) + repr(client_holder["c"])
    assert ACCESS_TOKEN not in repr(vars(client_holder["c"]))
