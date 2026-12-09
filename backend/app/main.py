"""Application factory. Later slices add the remaining routers and the scheduler."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3

import anyio
import httpx
from fastapi import FastAPI

from app import __version__, auth, db
from app.api import auth as auth_api
from app.api import devices as devices_api
from app.api import events as events_api
from app.api import health as health_api
from app.api import lists as lists_api
from app.api import ws as ws_api
from app.api.deps import Clock
from app.api.errors import install_handlers
from app.api.guard import ApiGuardMiddleware
from app.bus import EventBus
from app.config import Settings
from app.notifier import Notifier, NtfyClient, WsHub
from app.timeutil import utcnow


def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.basicConfig(level=settings.log_level)
    try:
        # Checked before connect(), which would switch a restored copy to WAL.
        db.check_schema_file(settings.db_path)
    except db.SchemaTooNewError as e:
        logging.getLogger(__name__).error("%s", e)
        raise
    conn: sqlite3.Connection = db.connect(settings.db_path)
    try:
        db.migrate(conn)
    finally:
        conn.close()
    settings.tmp_dir.mkdir(parents=True, exist_ok=True)
    settings.rules_dir.mkdir(parents=True, exist_ok=True)

    def build_notifier(app: FastAPI) -> httpx.AsyncClient:
        http = httpx.AsyncClient()
        ntfy = NtfyClient(settings.ntfy_url, settings.ntfy_token, settings.ntfy_topic, http)
        app.state.notifier = Notifier(ntfy, app.state.ws_hub, app.state.clock)
        return http

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.pool.closed:  # a second lifespan cycle (e.g. a second TestClient) gets a new pool
            app.state.pool = db.ConnectionPool(settings.db_path, size=settings.db_pool_size)
        app.state.db_limiter = anyio.CapacityLimiter(app.state.pool.size)  # api/deps.py db_slot
        app.state.ws_hub.bind_loop(asyncio.get_running_loop())
        if app.state.ntfy_http.is_closed:  # a second lifespan cycle
            app.state.ntfy_http = build_notifier(app)
        consumer = asyncio.create_task(app.state.bus.run())
        try:
            yield
        finally:
            app.state.ws_hub.bind_loop(None)
            await app.state.ntfy_http.aclose()
            consumer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await consumer
            app.state.pool.close()

    app = FastAPI(
        title="Asistente",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.pool = db.ConnectionPool(settings.db_path, size=settings.db_pool_size)
    # Replaced at startup; set here too for apps used without their lifespan.
    app.state.db_limiter = anyio.CapacityLimiter(app.state.pool.size)
    app.state.clock = clock or utcnow
    app.state.bus = EventBus()
    app.state.rate_limiter = auth.RateLimiter(settings.rate_per_minute, settings.rate_burst)
    app.state.pair_lockout = auth.PairLockout()
    app.state.ws_hub = WsHub()
    app.state.ws_timings = ws_api.WsTimings()
    app.state.ntfy_http = build_notifier(app)
    install_handlers(app)
    app.add_middleware(ApiGuardMiddleware)
    app.include_router(health_api.router)
    app.include_router(auth_api.router)
    app.include_router(devices_api.router)
    app.include_router(events_api.router)
    app.include_router(lists_api.router)
    app.include_router(ws_api.router)
    return app


_default_app: FastAPI | None = None


def __getattr__(name: str):
    """``uvicorn app.main:app`` -> app built from the environment, lazily, so importing this module in
    tests never touches a real database."""
    global _default_app
    if name == "app":
        if _default_app is None:
            _default_app = create_app()
        return _default_app
    raise AttributeError(name)
