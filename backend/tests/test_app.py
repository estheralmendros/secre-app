"""create_app wiring: schema check, migrations, pool, limiter, bus lifespan, deps."""

import asyncio
import dataclasses

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

from app import db
from app.api.deps import get_conn, get_now, require_device
from app.bus import Event
from app.main import create_app
from tests.conftest import LOGIN, direct_headers


def test_create_app_migrates_a_fresh_db(app, conn):
    assert db.schema_version(conn) == 4


def test_create_app_refuses_a_newer_schema_and_leaves_the_file_identical(settings):
    c = db.connect(settings.db_path)
    db.migrate(c)
    c.execute("INSERT INTO schema_migrations VALUES (99, 't')")
    c.close()
    before = settings.db_path.read_bytes()
    with pytest.raises(db.SchemaTooNewError):
        create_app(settings)
    assert settings.db_path.read_bytes() == before


def test_create_app_creates_rules_and_tmp_dirs(app, settings):
    assert settings.rules_dir.is_dir() and settings.tmp_dir.is_dir()


def test_app_attribute_is_lazy(monkeypatch, settings):
    import app.main as main

    monkeypatch.setattr(main, "_default_app", None)
    monkeypatch.setenv("ASSISTANT_DB_PATH", str(settings.db_path))
    monkeypatch.setenv("ASSISTANT_RULES_DIR", str(settings.rules_dir))
    monkeypatch.setenv("ASSISTANT_TAILSCALE_LOGINS", LOGIN)
    assert main.app is main.app
    with pytest.raises(AttributeError):
        main.nope  # noqa: B018


def test_clock_is_injected(app, clock):
    assert app.state.clock is clock


def _probe_router() -> APIRouter:
    r = APIRouter()

    @r.get("/probe/now")
    def now(n=Depends(get_now)):
        return {"now": n.isoformat()}

    @r.get("/probe/conn")
    def conn_(c=Depends(get_conn)):
        return {"fk": c.execute("PRAGMA foreign_keys").fetchone()[0]}

    @r.get("/probe/device")
    def device(d=Depends(require_device)):
        return {"device": d}

    return r


def test_deps_get_now_and_get_conn(app, paired_client):
    app.include_router(_probe_router())
    assert paired_client.get("/probe/now").json() == {"now": "2026-12-09T07:00:00+00:00"}
    assert paired_client.get("/probe/conn").json() == {"fk": 1}


def test_require_device_is_401_without_a_device(app, client):
    app.include_router(_probe_router())
    r = client.get("/probe/device")  # the guard already answers 401 without a token
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"


def test_require_device_reads_the_device_the_guard_put_in_the_scope(app, paired_client):
    app.include_router(_probe_router())
    device = paired_client.get("/probe/device").json()["device"]
    assert device["id"] == paired_client.device["id"] and device["name"] == "pixel-8"


def test_require_device_raises_401_when_the_scope_has_no_device():
    from starlette.requests import Request

    from app.api.errors import ApiError

    with pytest.raises(ApiError) as e:
        require_device(Request({"type": "http", "headers": []}))
    assert e.value.status == 401


def test_lifespan_runs_the_bus_and_cancels_it(app):
    seen: list[str] = []

    async def handler(event: Event) -> None:
        seen.append(event.type)

    app.state.bus.subscribe(handler)
    with TestClient(app) as c:
        import datetime as dt

        c.portal.call(app.state.bus.publish, Event("a.b", dt.datetime(2026, 1, 1, tzinfo=dt.UTC), None, {}))
        c.portal.call(asyncio.sleep, 0.1)
    assert seen == ["a.b"]


def test_a_second_lifespan_cycle_gets_a_working_pool(app, conn, clock):
    app.include_router(_probe_router())
    headers = direct_headers(conn, clock)
    for _ in range(2):
        with TestClient(app, headers=headers) as c:
            assert c.get("/probe/conn").status_code == 200
    assert app.state.pool.closed


def test_the_pool_and_the_limiter_follow_db_pool_size(settings, clock):
    app = create_app(dataclasses.replace(settings, db_pool_size=2), clock=clock)
    assert app.state.pool.size == 2
    assert app.state.db_limiter.total_tokens == 2
    for _ in range(2):  # second lifespan: a new pool, same size
        with TestClient(app):
            assert app.state.pool.size == 2
            assert app.state.db_limiter.total_tokens == 2


def test_pool_timeout_reaches_the_client_as_the_500_envelope(app, conn, clock, monkeypatch):
    app.include_router(_probe_router())
    headers = direct_headers(conn, clock)
    pool = app.state.pool
    monkeypatch.setattr(pool, "timeout", 0.1)
    holders = [pool.connection() for _ in range(pool.size)]
    for h in holders:
        h.__enter__()
    try:
        with TestClient(app, raise_server_exceptions=False, headers=headers) as c:
            r = c.get("/probe/conn")
            assert r.status_code == 500
            assert r.json()["error"]["code"] == "INTERNAL_ERROR"
    finally:
        for h in holders:
            h.__exit__(None, None, None)


def test_limiter_wait_timeout_reaches_the_client_as_the_500_envelope(app, conn, clock, monkeypatch):
    app.include_router(_probe_router())
    headers = direct_headers(conn, clock)
    monkeypatch.setattr(app.state.pool, "timeout", 0.1)
    with TestClient(app, raise_server_exceptions=False, headers=headers) as c:
        limiter = app.state.db_limiter
        tokens = [object() for _ in range(app.state.pool.size)]
        for t in tokens:
            c.portal.call(limiter.acquire_on_behalf_of, t)
        try:
            r = c.get("/probe/conn")
            assert r.status_code == 500 and r.json()["error"]["code"] == "INTERNAL_ERROR"
        finally:
            for t in tokens:
                c.portal.call(limiter.release_on_behalf_of, t)
        assert c.get("/probe/conn").status_code == 200


def _patch_lifecycle(app, monkeypatch, order):
    async def run():
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            order.append("consumer")
            raise

    monkeypatch.setattr(app.state.bus, "run", run)
    http, pool = app.state.ntfy_http, app.state.pool
    real_aclose, real_close = http.aclose, pool.close

    async def aclose():
        order.append("http")
        await real_aclose()

    def close():
        order.append("pool")
        real_close()

    monkeypatch.setattr(http, "aclose", aclose)
    monkeypatch.setattr(pool, "close", close)


def test_shutdown_stops_the_consumer_before_closing_httpx_and_the_pool(app, monkeypatch):
    order: list[str] = []
    _patch_lifecycle(app, monkeypatch, order)
    with TestClient(app):
        import time

        time.sleep(0.2)  # let the consumer task start
    assert order == ["consumer", "http", "pool"]


def test_a_startup_failure_still_releases_every_resource(app, monkeypatch):
    order: list[str] = []
    _patch_lifecycle(app, monkeypatch, order)
    tasks: list[asyncio.Task] = []
    real_create_task = asyncio.create_task

    def create_task(coro, **kw):
        task = real_create_task(coro, **kw)
        tasks.append(task)
        return task

    def boom():
        raise RuntimeError("scheduler broke")

    monkeypatch.setattr(asyncio, "create_task", create_task)
    monkeypatch.setattr(app.state.scheduler, "start", boom)
    with pytest.raises(RuntimeError, match="scheduler broke"), TestClient(app):
        pass
    assert app.state.pool.closed
    assert app.state.ntfy_http.is_closed
    consumers = [t for t in tasks if t.get_coro().__name__ == "run"]
    assert consumers and all(t.done() for t in consumers)


# --- local search wiring ----------------------------------------------------------------------------------


def test_search_without_a_file_starts_with_documents_off(app, client):
    assert client.get("/api/health").status_code == 200
    svc = app.state.services["search"]
    assert svc.documents_enabled is False and svc.enabled is True
    assert svc.status().watcher is False
    assert app.state.search_config is None


def test_search_night_job_has_the_default_cron_without_a_config(app):
    from app.search.config import DEFAULT_NIGHT_CRON

    spec = app.state.registry.jobs["search:night"]
    assert spec.cron == DEFAULT_NIGHT_CRON and spec.catch_up is False
    assert app.state.registry.jobs["search:reconcile"].every_s == 300
    assert app.state.registry.jobs["search:queue"].every_s == 60


def search_settings(settings, tmp_path, cron="15 3 * * *"):
    folder = tmp_path / "docs"
    folder.mkdir(exist_ok=True)
    (folder / "a.md").write_text("hola", encoding="utf-8")
    path = tmp_path / "search.yml"
    path.write_text(f"folders:\n  - name: notas\n    path: {folder.as_posix()}\nnight_cron: '{cron}'\n")
    return dataclasses.replace(settings, search_config_path=path), folder


@pytest.fixture
def posix_paths(monkeypatch):
    from app.search import config as search_config

    monkeypatch.setattr(search_config, "_well_formed", lambda path: True)


def test_search_night_job_uses_the_configured_cron(settings, tmp_path, clock, posix_paths):
    s, _ = search_settings(settings, tmp_path)
    app = create_app(s, clock=clock)
    assert app.state.registry.jobs["search:night"].cron == "15 3 * * *"
    assert app.state.registry.jobs["search:night"].catch_up is False


def test_two_lifespan_cycles_leave_one_watcher_and_no_subprocess(settings, tmp_path, clock, posix_paths):
    s, _ = search_settings(settings, tmp_path)
    app = create_app(s, clock=clock)
    seen = []
    for _ in range(2):
        with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
            svc = app.state.services["search"]
            assert svc.enabled and svc.documents_enabled and svc.status().watcher is True
            seen.append(svc)
    first, second = seen
    assert first is not second
    for svc in seen:
        assert svc.status().watcher is False and svc.status().indexer_running is None
        assert svc._watcher_task is None and svc._proc is None and svc.enabled is False


def test_a_missing_fts5_does_not_stop_the_app(settings, clock, monkeypatch):
    from app.search import store

    monkeypatch.setattr(store, "fts5_available", lambda: False)
    app = create_app(settings, clock=clock)
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}) as c:
        assert c.get("/api/health").status_code == 200
        assert app.state.services["search"].enabled is False


def test_search_service_stops_before_the_scheduler_shuts_down(app, monkeypatch):
    order = []
    orig = app.state.scheduler.shutdown

    async def shutdown():
        order.append("scheduler")
        await orig()

    monkeypatch.setattr(app.state.scheduler, "shutdown", shutdown)
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
        svc = app.state.services["search"]
        orig_stop = svc.stop

        async def stop():
            order.append("search")
            await orig_stop()

        svc.stop = stop
    assert order == ["search", "scheduler"]


def test_context_file_is_wired_seeded_and_live(app, settings):
    from app.context.config import EMPTY_CONTEXT_CONFIG

    assert app.state.context_file.current == EMPTY_CONTEXT_CONFIG  # not started without the lifespan
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}):
        assert (settings.rules_dir / "context.yml").exists()
        assert "casa" in app.state.context_file.current.modes
        assert app.state.context_file.status.error is None
        assert not any(e.file == "context.yml" for e in app.state.rules.current.errors)
