"""Application factory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import sqlite3
from functools import partial

import anyio
import httpx
from fastapi import FastAPI

from app import __version__, auth, db
from app.agenda.config import load_calendar_config
from app.agenda.service import CALENDAR_HTTP_TIMEOUT_S, CalendarService
from app.api import auth as auth_api
from app.api import calendar as calendar_api
from app.api import context as context_api
from app.api import devices as devices_api
from app.api import email as email_api
from app.api import events as events_api
from app.api import health as health_api
from app.api import lists as lists_api
from app.api import rules as rules_api
from app.api import runs as runs_api
from app.api import search as search_api
from app.api import voice as voice_api
from app.api import ws as ws_api
from app.api.deps import Clock, db_slot
from app.api.errors import install_handlers
from app.api.guard import ApiGuardMiddleware
from app.bus import EventBus
from app.changes import ChangeFeed
from app.config import Settings
from app.context.config import EMPTY_CONTEXT_CONFIG, parse_context_config
from app.context.plugin import register_provider
from app.context.service import ContextService
from app.mail import imap
from app.mail.accounts import load_accounts
from app.mail.service import EmailService, EmailTimings
from app.notifier import Notifier, NtfyClient, WsHub
from app.rules.loader import EXAMPLE_DIR, RuleSet, RuleStore
from app.rules.registry import JobContext, Registry, default_registry
from app.rules.runner import RuleRunner, mark_interrupted_runs
from app.rules.sidefile import SideFile
from app.rules.wiring import make_event_handler, make_on_change
from app.scheduler import AssistantScheduler
from app.search.config import DEFAULT_NIGHT_CRON, load_search_config
from app.search.plugin import register_night_job
from app.search.service import SearchService
from app.timeutil import utcnow
from app.voice.commands import EMPTY_COMMANDS, parse_commands
from app.voice.dispatcher import VoiceDispatcher


def _load_context(settings: Settings, service: ContextService) -> None:
    conn = db.connect(settings.db_path)  # not the pool: startup must not depend on a free pooled connection
    try:
        service.load(conn)
    finally:
        conn.close()


def _fix_interrupted_runs(settings: Settings) -> None:
    conn = db.connect(settings.db_path)  # not the pool: startup must not depend on a free pooled connection
    try:
        mark_interrupted_runs(conn)
    finally:
        conn.close()


async def _cancel(task: asyncio.Task) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    registry: Registry | None = None,
    *,
    imap_connect: imap.ImapConnect | None = None,
    calendar_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.basicConfig(level=settings.log_level)
    # Before the db and the pool: a bad accounts file refuses to start, like a bad env var.
    email_accounts = load_accounts(settings.email_accounts_path, explicit=settings.email_accounts_explicit)
    calendar_config = load_calendar_config(
        settings.calendar_config_path, explicit=settings.calendar_config_explicit
    )
    search_config = load_search_config(settings.search_config_path, explicit=settings.search_config_explicit)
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
        app.state.notifier = Notifier(
            ntfy,
            app.state.ws_hub,
            app.state.clock,
            mode_policy=lambda now: app.state.services["context"].policy(now),
        )
        return http

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.pool.closed:  # a second lifespan cycle (e.g. a second TestClient) gets a new pool
            app.state.pool = db.ConnectionPool(settings.db_path, size=settings.db_pool_size)
        app.state.db_limiter = anyio.CapacityLimiter(app.state.pool.size)  # api/deps.py db_slot
        app.state.ws_hub.bind_loop(asyncio.get_running_loop())
        app.state.changes.bind_loop(asyncio.get_running_loop())
        if app.state.ntfy_http.is_closed:  # a second lifespan cycle
            app.state.ntfy_http = build_notifier(app)
        consumer: asyncio.Task | None = None
        watcher: asyncio.Task | None = None
        context_watcher: asyncio.Task | None = None
        commands_watcher: asyncio.Task | None = None
        email_service: EmailService | None = None
        calendar_service: CalendarService | None = None
        search_service: SearchService | None = None
        calendar_http: httpx.AsyncClient | None = None
        try:  # starts right after the first resource exists: a startup failure releases everything too
            app.state.loop = asyncio.get_running_loop()
            # Before the first rules load, so the hook sees the startup ruleset.
            calendar_http = httpx.AsyncClient(
                timeout=CALENDAR_HTTP_TIMEOUT_S, transport=app.state.calendar_transport
            )
            calendar_service = CalendarService(
                app.state.calendar_config,
                pool=app.state.pool,
                db_slot=lambda: db_slot(app),
                bus=app.state.bus,
                notifier=app.state.notifier,
                clock=app.state.clock,
                http=calendar_http,
                touch=app.state.changes.touch,
            )
            app.state.services["calendar"] = calendar_service
            search_service = SearchService(
                app.state.search_config,
                db_path=settings.search_db_path,
                config_path=settings.search_config_path,
                clock=app.state.clock,
            )
            app.state.services["search"] = search_service
            app.state.ruleset_hooks.append(calendar_service.on_ruleset)
            await asyncio.to_thread(app.state.context_file.start)  # before the rules and the first event
            await asyncio.to_thread(app.state.commands_file.start)
            await asyncio.to_thread(
                _load_context, settings, app.state.services["context"]
            )  # before the consumer
            await asyncio.to_thread(app.state.rules.start)  # stale tmp cleanup, seeding, first load
            await asyncio.to_thread(_fix_interrupted_runs, settings)  # before the consumer starts
            app.state.bus.set_default_handler(make_event_handler(app))
            consumer = asyncio.create_task(app.state.bus.run())
            app.state.scheduler.pool = app.state.pool
            app.state.scheduler.start()  # after the consumer: catch-up events need it
            email_service = EmailService(
                email_accounts,
                pool=app.state.pool,
                db_slot=lambda: db_slot(app),
                bus=app.state.bus,
                notifier=app.state.notifier,
                clock=app.state.clock,
                timings=app.state.email_timings,
                connect=imap_connect or imap.connect,
                touch=app.state.changes.touch,
            )
            app.state.services["email"] = email_service
            if email_service.enabled:
                await email_service.start()  # logins happen in the watcher tasks, never here
            else:
                logging.getLogger(__name__).info("email disabled")
            if calendar_service.enabled:
                await calendar_service.start()  # the first sync runs in a task: startup never waits
            else:
                logging.getLogger(__name__).info("calendar disabled")
            await search_service.start()  # never raises: no FTS5 or a bad search.db leaves it disabled
            watcher = asyncio.create_task(app.state.rules.watch())
            context_watcher = asyncio.create_task(app.state.context_file.watch())
            commands_watcher = asyncio.create_task(app.state.commands_file.watch())
            yield
        finally:
            # Producers, then the consumer (an in-flight handler may notify), then httpx, then the pool.
            if watcher is not None:
                await _cancel(watcher)
            if context_watcher is not None:
                await _cancel(context_watcher)
            if commands_watcher is not None:
                await _cancel(commands_watcher)
            if email_service is not None:
                await email_service.stop()
            if calendar_service is not None:
                await calendar_service.stop()
                with contextlib.suppress(ValueError):  # a second cycle must not find the old hook
                    app.state.ruleset_hooks.remove(calendar_service.on_ruleset)
            if search_service is not None:  # before the scheduler: its _stopping guard blocks late jobs
                await search_service.stop()
            await app.state.scheduler.shutdown()
            app.state.loop = None
            app.state.ws_hub.bind_loop(None)
            await app.state.changes.drain()
            app.state.changes.bind_loop(None)
            if consumer is not None:
                await _cancel(consumer)
            if calendar_http is not None:
                await calendar_http.aclose()
            await app.state.ntfy_http.aclose()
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
    app.state.email_accounts = email_accounts
    app.state.calendar_config = calendar_config
    app.state.search_config = search_config
    app.state.calendar_transport = calendar_transport  # used by the lifespan's httpx client
    app.state.services = {}  # feature services for rule actions (ActionContext.services), e.g. "email"
    app.state.pool = db.ConnectionPool(settings.db_path, size=settings.db_pool_size)
    # Replaced at startup; set here too for apps used without their lifespan.
    app.state.db_limiter = anyio.CapacityLimiter(app.state.pool.size)
    app.state.clock = clock or utcnow
    app.state.file_link_key = secrets.token_bytes(32)  # signs document links; never stored or logged
    app.state.bus = EventBus()
    app.state.rate_limiter = auth.RateLimiter(settings.rate_per_minute, settings.rate_burst)
    app.state.pair_lockout = auth.PairLockout()
    app.state.ws_hub = WsHub()
    app.state.changes = ChangeFeed(app.state.ws_hub, app.state.clock)
    app.state.services["changes"] = app.state.changes  # rule actions: app.changes.touch_from
    app.state.ws_timings = ws_api.WsTimings()
    app.state.email_timings = EmailTimings()
    app.state.ntfy_http = build_notifier(app)
    # Rules: the registry is built once; plugins of later features register into it before this point.
    app.state.registry = registry or default_registry()
    register_night_job(app.state.registry, search_config.night_cron if search_config else DEFAULT_NIGHT_CRON)
    app.state.loop = None  # set by the lifespan; RuleStore.on_change needs it
    app.state.ruleset = RuleSet()  # last snapshot applied on the loop (apply_ruleset)
    app.state.ruleset_hooks = []  # async callables(RuleSet) run by apply_ruleset, e.g. scheduler.rebuild
    app.state.rules = RuleStore(settings.rules_dir, app.state.registry, make_on_change(app))
    app.state.runner = RuleRunner(app, app.state.registry)
    app.state.context_file = SideFile(
        settings.rules_dir / "context.yml",
        parse_context_config,
        EMPTY_CONTEXT_CONFIG,
        example=EXAMPLE_DIR / "context.yml",
        clock=app.state.clock,
    )
    app.state.services["context"] = ContextService(
        lambda: app.state.pool,
        app.state.context_file,
        app.state.bus,
        app.state.clock,
        touch=app.state.changes.touch,
    )
    register_provider(app.state.registry, app.state.services["context"])
    app.state.commands_file = SideFile(
        settings.rules_dir / "commands.yml",
        partial(parse_commands, registry=app.state.registry),
        EMPTY_COMMANDS,
        example=EXAMPLE_DIR / "commands.yml",
        clock=app.state.clock,
    )
    app.state.voice = VoiceDispatcher(app, app.state.registry)

    def job_context(now) -> JobContext:
        return JobContext(
            now=now,
            settings=settings,
            pool=app.state.pool,
            bus=app.state.bus,
            notifier=app.state.notifier,
            http=app.state.ntfy_http,
            db_slot=lambda: db_slot(app),
            services=app.state.services,
        )

    app.state.scheduler = AssistantScheduler(
        app.state.bus,
        app.state.pool,
        app.state.clock,
        app.state.registry,
        job_context=job_context,
        slot=lambda: db_slot(app),
        touch=app.state.changes.touch,
    )
    app.state.ruleset_hooks.append(app.state.scheduler.rebuild)

    async def touch_rules(_ruleset: RuleSet) -> None:
        app.state.changes.touch("rules")

    app.state.ruleset_hooks.append(touch_rules)
    install_handlers(app)
    app.add_middleware(ApiGuardMiddleware)
    app.include_router(health_api.router)
    app.include_router(auth_api.router)
    app.include_router(devices_api.router)
    app.include_router(events_api.router)
    app.include_router(lists_api.router)
    app.include_router(rules_api.router)
    app.include_router(runs_api.router)
    app.include_router(email_api.status_router)
    app.include_router(email_api.inbox_router)
    app.include_router(calendar_api.router)
    app.include_router(context_api.router)
    app.include_router(search_api.router)
    app.include_router(voice_api.router)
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
