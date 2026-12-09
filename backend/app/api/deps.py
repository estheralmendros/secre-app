"""FastAPI dependencies: settings, clock, DB connection per request, authenticated device."""

from __future__ import annotations

import contextlib
import datetime as dt
import sqlite3
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import anyio
from fastapi import Depends, FastAPI, Request

from app import db
from app.api.errors import ApiError
from app.config import Settings

Clock = Callable[[], dt.datetime]

UNAUTHORIZED_MESSAGE = "Token de dispositivo no válido o revocado."


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_clock(request: Request) -> Clock:
    return request.app.state.clock


def get_now(clock: Clock = Depends(get_clock)) -> dt.datetime:
    return clock()


@contextlib.asynccontextmanager
async def db_slot(app: FastAPI) -> AsyncIterator[None]:
    """Wait for a free pooled connection in async code, before any worker thread is used.

    ``app.state.db_limiter`` has as many tokens as the pool has connections, so a holder always finds an
    idle connection and the borrow in the thread never blocks. Waiting in a worker thread instead let
    waiters occupy every thread, so the holders could not run and release.
    Waiting longer than the pool timeout raises PoolTimeoutError (-> 500 INTERNAL_ERROR)."""
    limiter: anyio.CapacityLimiter = app.state.db_limiter
    token = object()  # borrower identity: acquire and release need not run in the same task
    try:
        with anyio.fail_after(app.state.pool.timeout):
            await limiter.acquire_on_behalf_of(token)
    except TimeoutError:
        raise db.PoolTimeoutError("Todas las conexiones a la base de datos están ocupadas") from None
    try:
        yield
    finally:
        limiter.release_on_behalf_of(token)


async def _db_slot(request: Request) -> AsyncIterator[None]:
    async with db_slot(request.app):
        yield


def get_conn(request: Request, _slot: None = Depends(_db_slot)) -> Iterator[sqlite3.Connection]:
    """One pooled connection per request, returned afterwards.

    Runs in the threadpool after ``_db_slot`` reserved a connection; FastAPI tears dependencies down in
    reverse order, so the connection is returned before the slot."""
    with request.app.state.pool.connection() as conn:
        yield conn


def require_device(request: Request) -> Any:
    """The authenticated ``Device`` the guard middleware (api/guard.py) put in ``scope["state"]["device"]``.

    Missing means the guard did not authenticate the request: answer 401 rather than serve it."""
    device = request.scope.get("state", {}).get("device")
    if device is None:
        raise ApiError(401, "UNAUTHORIZED", UNAUTHORIZED_MESSAGE)
    return device
