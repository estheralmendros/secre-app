"""App + CalendarService + rule files for the prd3 tests (starting publisher, summary action)."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as dt

import httpx

from app.agenda.service import CalendarService
from app.agenda.store import UPCOMING_SQL  # noqa: F401  (re-exported for plan tests)
from app.api.deps import db_slot
from app.bus import BusFull
from tests.agenda_fixtures import write_config
from tests.rules_helpers import registry_with_actions
from tests.rules_runtime import build_app, handle


class FakeBus:
    """Collects published events; ``full`` makes ``publish`` raise BusFull."""

    def __init__(self):
        self.events = []
        self.full = False

    def publish(self, event):
        if self.full:
            raise BusFull("full")
        self.events.append(event)


def insert_event(
    conn, gid, start, end=None, *, cal="primary", title="Reunion", all_day=0, transparent=0, **over
):
    """Insert a timed ``events`` row (start/end aware datetimes or ISO strings)."""
    iso = lambda d: d if isinstance(d, str) else d.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    end = end or start + dt.timedelta(hours=1)
    cols = {
        "calendar_id": cal,
        "google_id": gid,
        "title": title,
        "start_utc": iso(start),
        "end_utc": iso(end),
        "all_day": all_day,
        "transparent": transparent,
        "synced_at": "2026-12-09T00:00:00Z",
    }
    cols.update(over)
    conn.execute(
        f"INSERT INTO events({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(cols.values())
    )


_OPEN: list[tuple] = []  # (app, http client) of every make_app call, closed by ``close_open_apps``


def close_open_apps() -> None:
    """Close the pool and the httpx client of every app built by ``make_app`` (conftest autouse fixture)."""
    while _OPEN:
        app, http = _OPEN.pop()
        asyncio.run(http.aclose())
        app.state.pool.close()


def make_app(settings, clock, tmp_path, files, *, calendar=True, **cfg):
    """App (no lifespan) with rule files loaded and a CalendarService in ``app.state.services``.

    Closed by the autouse fixture in conftest.py (``close_open_apps``) after each test."""
    if calendar:
        path = write_config(tmp_path / "calendar.yml", **cfg)
        settings = dataclasses.replace(settings, calendar_config_path=path, calendar_config_explicit=True)
    app = build_app(settings, clock, files, registry_with_actions())

    @contextlib.asynccontextmanager
    async def slot():
        async with db_slot(app):
            yield

    http = httpx.AsyncClient()
    _OPEN.append((app, http))
    service = CalendarService(
        app.state.calendar_config,
        pool=app.state.pool,
        db_slot=slot,
        bus=FakeBus(),
        notifier=app.state.notifier,
        clock=clock,
        http=http,
    )
    app.state.services["calendar"] = service
    asyncio.run(service.on_ruleset(app.state.rules.current))
    return app, service


def dispatch(app, service):
    """Hand every published event to the rule runner (what the bus consumer does)."""
    for event in service._bus.events:
        handle(app, event)
    service._bus.events.clear()
