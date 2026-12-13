"""service.py: SearchService with a fake spawn, FakeClock and temp databases (prd3 section 5)."""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import logging
import os
import sqlite3
import sys
from pathlib import Path

import pytest

from app import db
from app.search import config as search_config
from app.search import reconcile, scanner, service, store
from app.search.config import DEFAULT_EXTENSIONS, DEFAULT_NIGHT_CRON, Folder, Limits, SearchConfig
from app.search.query import parse_query
from app.search.service import SearchService
from app.search.store import set_meta
from app.timeutil import iso_utc
from tests.conftest import FakeClock

SHA = "ab" * 32
BACKEND = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _posix_paths(monkeypatch):
    monkeypatch.setattr(search_config, "_well_formed", lambda path: True)
    monkeypatch.setattr(service, "KILL_TIMEOUT_S", 0.2)
    scanner._forbidden_logged.clear()


def arun(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))

    return wrapper


class FakeProc:
    def __init__(self, *, exits_on_terminate=True):
        self.returncode = None
        self.signals: list[str] = []
        self.exits_on_terminate = exits_on_terminate
        self._done = asyncio.Event()

    async def wait(self):
        await self._done.wait()
        return self.returncode

    def finish(self, code=0):
        self.returncode = code
        self._done.set()

    def terminate(self):
        self.signals.append("TERM")
        if self.exits_on_terminate:
            self.finish(-15)

    def kill(self):
        self.signals.append("KILL")
        self.finish(-9)


class FakeSpawn:
    def __init__(self, *, raises=None, exits_on_terminate=True):
        self.calls: list[tuple[tuple, dict]] = []
        self.procs: list[FakeProc] = []
        self.raises = raises
        self.exits_on_terminate = exits_on_terminate

    async def __call__(self, *argv, **kwargs):
        if self.raises is not None:
            raise self.raises
        self.calls.append((argv, kwargs))
        proc = FakeProc(exits_on_terminate=self.exits_on_terminate)
        self.procs.append(proc)
        return proc

    def modes(self):
        return [argv[argv.index("app.search.indexer") + 1] for argv, _ in self.calls]


class Env:
    def __init__(self, tmp_path, clock):
        self.tmp = tmp_path
        self.clock = clock
        self.root = tmp_path / "notas"
        self.root.mkdir()
        (self.root / "a.md").write_text("hola mundo", encoding="utf-8")
        self.folder = Folder("notas", self.root, ())
        self.spawn = FakeSpawn()

    def config(self, **limits) -> SearchConfig:
        return SearchConfig(
            (self.folder,), frozenset(DEFAULT_EXTENSIONS), Limits(**limits), DEFAULT_NIGHT_CRON, SHA
        )

    def make(self, config="default", spawn="default") -> SearchService:
        return SearchService(
            self.config() if config == "default" else config,
            db_path=self.tmp / "search.db",
            config_path=self.tmp / "search.yml",
            clock=self.clock,
            spawn=self.spawn if spawn == "default" else spawn,
        )

    def read(self, sql, *args):
        c = sqlite3.connect(self.tmp / "search.db")
        try:
            return c.execute(sql, args).fetchall()
        finally:
            c.close()


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path, FakeClock())


async def started(env, **kw) -> SearchService:
    svc = env.make(**kw)
    await svc.start()
    return svc


def queue_row(env, source_id="notas/a.md"):
    c = db.connect(env.tmp / "search.db")
    try:
        with db.transaction(c):
            c.execute(
                "INSERT OR REPLACE INTO queue (source_id, root, path, queued_at) VALUES (?, 'notas', ?, ?)",
                (source_id, source_id.split("/", 1)[1], iso_utc(env.clock())),
            )
    finally:
        c.close()


def set_flag(env, key, value):
    c = db.connect(env.tmp / "search.db")
    try:
        with db.transaction(c):
            set_meta(c, key, value)
    finally:
        c.close()


# --- start / stop ---------------------------------------------------------------------------------------


@arun
async def test_init_does_no_io_and_start_enables(env):
    svc = env.make()
    assert svc.enabled is False and svc.documents_enabled is True and svc.pool is None
    assert not (env.tmp / "search.db").exists()
    await svc.start()
    try:
        assert svc.enabled is True and svc.pool is not None and (env.tmp / "search.db").exists()
        assert svc.status().fts5 is True
    finally:
        await svc.stop()


@arun
async def test_start_marks_unfinished_runs_interrupted(env):
    c = store.open_search_db(env.tmp / "search.db")
    run_id = store.start_run(c, "night", env.clock())
    done = store.start_run(c, "queue", env.clock())
    store.finish_run(c, done, env.clock(), "ok")
    c.close()
    svc = await started(env)
    try:
        rows = dict(env.read("SELECT id, outcome || '|' || COALESCE(finished_at, '') FROM index_runs"))
        assert rows[run_id] == f"interrupted|{iso_utc(env.clock())}"
        assert rows[done].startswith("ok|")
    finally:
        await svc.stop()


@arun
async def test_start_without_fts5_stays_disabled_and_logs_once(env, monkeypatch, caplog):
    monkeypatch.setattr(store, "fts5_available", lambda: False)
    with caplog.at_level(logging.ERROR, logger="app.search.service"):
        svc = await started(env)
    assert svc.enabled is False and svc.status().fts5 is False
    assert caplog.text.count("search disabled: SQLite has no FTS5") == 1
    await svc.stop()  # must not raise


@arun
async def test_start_with_a_too_new_search_db_stays_disabled(env, caplog):
    c = store.open_search_db(env.tmp / "search.db")
    c.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (999, 'x')")
    c.close()
    with caplog.at_level(logging.ERROR, logger="app.search.service"):
        svc = await started(env)
    assert svc.enabled is False
    assert "search disabled: SchemaTooNewError" in caplog.text
    await svc.stop()


@arun
async def test_start_with_a_corrupt_search_db_stays_disabled(env, caplog):
    (env.tmp / "search.db").write_bytes(b"this is not a sqlite database" * 100)
    with caplog.at_level(logging.ERROR, logger="app.search.service"):
        svc = await started(env)
    assert svc.enabled is False and "search disabled: DatabaseError" in caplog.text
    await svc.stop()


@arun
async def test_documents_disabled_still_enables_search_without_watcher(env):
    svc = await started(env, config=None)
    try:
        assert svc.enabled is True and svc.documents_enabled is False
        assert svc.status().watcher is False
        set_flag(env, "reindex_now", "1")
        assert await svc.drain(env.clock()) is None
        assert env.spawn.calls == []
        assert env.read("SELECT value FROM meta WHERE key = 'reindex_now'") == []  # only cleared
        assert await svc.night(env.clock()) is None
    finally:
        await svc.stop()


@arun
async def test_stop_terminates_a_running_process(env):
    svc = await started(env)
    queue_row(env)
    assert await svc.drain(env.clock()) == "queue"
    proc = env.spawn.procs[0]
    await svc.stop()
    assert proc.signals == ["TERM"] and svc.status().indexer_running is None


@arun
async def test_stop_kills_after_the_timeout(env):
    env.spawn = FakeSpawn(exits_on_terminate=False)
    svc = await started(env)
    queue_row(env)
    await svc.drain(env.clock())
    await svc.stop()
    assert env.spawn.procs[0].signals == ["TERM", "KILL"]


@arun
async def test_after_stop_begins_drain_and_night_spawn_nothing(env):
    env.spawn = FakeSpawn(exits_on_terminate=False)
    svc = await started(env)
    queue_row(env)
    await svc.drain(env.clock())
    stopping = asyncio.create_task(svc.stop())
    await asyncio.sleep(0.02)  # in the grace period: the process ignores SIGTERM
    assert not stopping.done()
    env.spawn.procs[0].finish(0)
    queue_row(env, "notas/b.md")
    assert await svc.drain(env.clock()) is None
    assert await svc.night(env.clock()) is None
    await stopping
    assert env.spawn.modes() == ["queue"]


# --- drain / night --------------------------------------------------------------------------------------


@arun
async def test_drain_with_a_queued_row_starts_exactly_one_queue_process(env):
    svc = await started(env)
    try:
        assert await svc.drain(env.clock()) is None  # empty queue
        queue_row(env)
        assert await svc.drain(env.clock()) == "queue"
        assert svc.status().indexer_running == "queue"
        assert await svc.drain(env.clock()) is None  # still running
        assert env.spawn.modes() == ["queue"]
        env.spawn.procs[0].finish(0)
        await asyncio.sleep(0.02)
        assert svc.status().indexer_running is None
        assert await svc.drain(env.clock()) == "queue"  # the row is still there: next one
    finally:
        await svc.stop()


@arun
async def test_reindex_now_starts_full_first_and_clears_the_flag(env):
    svc = await started(env)
    try:
        queue_row(env)
        set_flag(env, "reindex_now", "1")
        assert await svc.drain(env.clock()) == "full"
        assert env.spawn.modes() == ["full"]
        assert env.read("SELECT value FROM meta WHERE key = 'reindex_now'") == []
    finally:
        await svc.stop()


@arun
async def test_reindex_now_flag_survives_when_the_full_run_cannot_start(env):
    env.spawn = FakeSpawn(raises=NotImplementedError())
    svc = await started(env)
    try:
        set_flag(env, "reindex_now", "1")
        assert await svc.drain(env.clock()) is None
        assert env.read("SELECT value FROM meta WHERE key = 'reindex_now'") == [("1",)]
    finally:
        await svc.stop()


@arun
async def test_reindex_now_flag_survives_a_running_night_and_the_full_run_starts_later(env):
    svc = await started(env)
    try:
        await svc.night(env.clock())
        set_flag(env, "reindex_now", "1")
        assert await svc.drain(env.clock()) is None
        assert env.read("SELECT value FROM meta WHERE key = 'reindex_now'") == [("1",)]
        env.spawn.procs[0].finish(0)
        await asyncio.sleep(0.02)
        assert await svc.drain(env.clock()) == "full"
        assert env.read("SELECT value FROM meta WHERE key = 'reindex_now'") == []
    finally:
        await svc.stop()


@arun
async def test_night_waits_for_a_running_queue(env):
    svc = await started(env)
    try:
        queue_row(env)
        await svc.drain(env.clock())
        night = asyncio.create_task(svc.night(env.clock()))
        await asyncio.sleep(0.05)
        assert not night.done() and env.spawn.modes() == ["queue"]
        env.spawn.procs[0].finish(0)
        assert await asyncio.wait_for(night, 2) == "night"
        assert env.spawn.modes() == ["queue", "night"]
    finally:
        await svc.stop()


@arun
async def test_argv_cwd_and_stdin(env, monkeypatch):
    monkeypatch.setattr(service.shutil, "which", lambda name: None)
    svc = await started(env)
    try:
        await svc.night(env.clock())
        argv, kwargs = env.spawn.calls[0]
        assert argv == (
            sys.executable,
            "-m",
            "app.search.indexer",
            "night",
            "--config",
            str(env.tmp / "search.yml"),
            "--db",
            str(env.tmp / "search.db"),
            "--config-sha256",
            SHA,
        )
        assert Path(kwargs["cwd"]) == BACKEND
        assert kwargs["stdin"] == asyncio.subprocess.DEVNULL
        assert "stdout" not in kwargs and "stderr" not in kwargs
    finally:
        await svc.stop()


@arun
async def test_argv_prefix_when_ionice_and_nice_exist(env, monkeypatch):
    monkeypatch.setattr(service.shutil, "which", lambda name: f"/usr/bin/{name}")
    svc = await started(env)
    try:
        await svc.night(env.clock())
        argv = env.spawn.calls[0][0]
        assert argv[:7] == ("ionice", "-c", "3", "nice", "-n", "19", sys.executable)
    finally:
        await svc.stop()


@arun
async def test_real_which_decides_the_prefix_on_this_platform(env):
    svc = await started(env)
    try:
        await svc.night(env.clock())
        argv = env.spawn.calls[0][0]
        if sys.platform.startswith("linux"):
            assert argv[:6] == ("ionice", "-c", "3", "nice", "-n", "19")
        elif sys.platform == "win32":
            assert argv[0] == sys.executable
    finally:
        await svc.stop()


@arun
async def test_a_spawn_raising_notimplemented_disables_indexing_but_not_search(env, caplog):
    env.spawn = FakeSpawn(raises=NotImplementedError())
    svc = await started(env)
    try:
        queue_row(env)
        with caplog.at_level(logging.WARNING, logger="app.search.service"):
            assert await svc.drain(env.clock()) is None
            assert await svc.drain(env.clock()) is None
            assert await svc.night(env.clock()) is None
        assert caplog.text.count("search indexer unavailable on this event loop") == 1
        assert svc.status().indexer_available is False and svc.enabled is True
        with svc.pool.connection() as conn:  # search itself works
            assert store.search(conn, parse_query("x"), kinds=frozenset({"doc"}), limit=5, offset=0) == (
                [],
                False,
            )
    finally:
        await svc.stop()


@arun
async def test_exit_codes_are_logged(env, caplog):
    svc = await started(env)
    try:
        with caplog.at_level(logging.WARNING, logger="app.search.service"):
            await svc.night(env.clock())
            env.spawn.procs[-1].finish(-9)
            await asyncio.sleep(0.02)
            await svc.night(env.clock())
            env.spawn.procs[-1].finish(3)
            await asyncio.sleep(0.02)
            assert await svc.night(env.clock()) is None  # refused until restart
        assert "search indexer night exited -9" in caplog.text
        assert caplog.text.count("search indexer refused: search.yml changed, restart the service") == 1
        assert "exited 3" not in caplog.text and "exited 0" not in caplog.text
    finally:
        await svc.stop()


@arun
async def test_exit_3_stops_every_spawn_until_restart(env):
    svc = await started(env)
    try:
        queue_row(env)
        assert await svc.drain(env.clock()) == "queue"
        env.spawn.procs[0].finish(3)
        await asyncio.sleep(0.02)
        set_flag(env, "reindex_now", "1")
        assert await svc.drain(env.clock()) is None
        assert await svc.night(env.clock()) is None
        assert env.spawn.modes() == ["queue"]
        assert env.read("SELECT value FROM meta WHERE key = 'reindex_now'") == [("1",)]
    finally:
        await svc.stop()


@arun
async def test_a_sigterm_exit_during_stop_is_not_warned(env, caplog):
    svc = await started(env)
    queue_row(env)
    await svc.drain(env.clock())
    with caplog.at_level(logging.WARNING, logger="app.search.service"):
        await svc.stop()
    assert "exited -15" not in caplog.text


@arun
async def test_disabled_documents_do_not_write_without_a_flag(env, monkeypatch):
    svc = await started(env, config=None)
    try:
        calls = []
        monkeypatch.setattr(SearchService, "_clear_flag", staticmethod(lambda c: calls.append(1)))
        await svc.drain(env.clock())
        assert calls == []
        set_flag(env, "reindex_now", "1")
        await svc.drain(env.clock())
        assert calls == [1]
    finally:
        await svc.stop()


@arun
async def test_start_survives_an_oserror_opening_the_db(env, monkeypatch, caplog):
    def boom(path):
        raise PermissionError("denied")

    monkeypatch.setattr(store, "open_search_db", boom)
    with caplog.at_level(logging.ERROR, logger="app.search.service"):
        svc = await started(env)
    assert svc.enabled is False and "search disabled: PermissionError" in caplog.text


@arun
async def test_a_dead_watcher_is_restarted_with_the_same_folders(env, caplog):
    svc = await started(env)
    try:
        first = svc._watcher_task
        assert first is not None
        first.cancel()
        await asyncio.sleep(0.02)
        assert first.done()
        with caplog.at_level(logging.WARNING, logger="app.search.service"):
            await svc.refresh_watcher()
        assert svc._watcher_task is not first and not svc._watcher_task.done()
        assert "search watcher restarted" in caplog.text
    finally:
        await svc.stop()


def test_full_reindex_pending_counts_reindex_now():
    counts = {
        "by_kind": {},
        "last_runs": {},
        "doc_status": {},
        "truncated": 0,
        "queue": 0,
        "last_reconcile_at": None,
        "full_reindex": False,
        "reindex_now": True,
    }
    st = service.SearchStatus.disabled()
    st = dataclasses.replace(st, counts=counts)
    assert st.as_dict()["full_reindex_pending"] is True


@arun
async def test_queue_runs_time_out(env, monkeypatch, caplog):
    monkeypatch.setattr(service, "QUEUE_TIMEOUT_S", 0.05)
    svc = await started(env)
    try:
        queue_row(env)
        with caplog.at_level(logging.WARNING, logger="app.search.service"):
            await svc.drain(env.clock())
            await asyncio.sleep(0.5)
        assert env.spawn.procs[0].signals == ["TERM"]
        assert svc.status().indexer_running is None
        assert "search indexer queue timed out" in caplog.text
    finally:
        await svc.stop()


# --- live callbacks -------------------------------------------------------------------------------------


@arun
async def test_on_change_queues_a_small_file(env):
    svc = await started(env)
    try:
        await svc.on_change("notas", env.root / "a.md")
        rows = env.read("SELECT source_id, root, path, queued_at FROM queue")
        assert rows == [("notas/a.md", "notas", "a.md", iso_utc(env.clock()))]
        env.clock.advance(seconds=30)
        await svc.on_change("notas", env.root / "a.md")
        assert env.read("SELECT queued_at FROM queue") == [(iso_utc(env.clock()),)]
    finally:
        await svc.stop()


@arun
async def test_on_change_ignores_large_hidden_ignored_and_unknown(env):
    (env.root / "big.md").write_bytes(b"x" * (3 * 2**20))
    (env.root / ".h.md").write_text("h", encoding="utf-8")
    (env.root / "c.odt").write_text("o", encoding="utf-8")
    (env.root / "d.md").mkdir()
    svc = await started(env)
    try:
        for name in ("big.md", ".h.md", "c.odt", "d.md", "missing.md"):
            await svc.on_change("notas", env.root / name)
        await svc.on_change("nope", env.root / "a.md")
        await svc.on_change("notas", env.tmp / "elsewhere.md")
        assert env.read("SELECT * FROM queue") == []
    finally:
        await svc.stop()


@arun
async def test_on_change_never_queues_a_symlink_out_of_the_folder(env):
    secret = env.tmp / "secret.txt"
    secret.write_text("top secret", encoding="utf-8")
    try:
        os.symlink(secret, env.root / "x.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    svc = await started(env)
    try:
        await svc.on_change("notas", env.root / "x.txt")
        assert env.read("SELECT * FROM queue") == []
    finally:
        await svc.stop()


def index_doc(env, svc, name="a.md"):
    c = db.connect(env.tmp / "search.db")
    try:
        with db.transaction(c):
            store.upsert_doc(
                c,
                store.DocRow("doc", f"notas/{name}", name, "hola", "", None, root="notas", path=name),
                env.clock(),
            )
    finally:
        c.close()


@arun
async def test_on_delete_removes_the_doc_and_its_queue_row(env):
    svc = await started(env)
    try:
        index_doc(env, svc)
        queue_row(env)
        (env.root / "a.md").unlink()
        (env.root / "keep.md").write_text("k", encoding="utf-8")  # the folder stays available
        await svc.on_delete("notas", env.root / "a.md")
        assert env.read("SELECT * FROM docs") == [] and env.read("SELECT * FROM queue") == []
        assert env.read("SELECT rowid FROM docs_fts") == []
    finally:
        await svc.stop()


@arun
async def test_on_delete_keeps_everything_when_the_file_still_exists(env):
    svc = await started(env)
    try:
        index_doc(env, svc)
        await svc.on_delete("notas", env.root / "a.md")
        assert len(env.read("SELECT * FROM docs")) == 1
    finally:
        await svc.stop()


@arun
async def test_on_delete_deletes_nothing_when_the_folder_vanished(env):
    svc = await started(env)
    try:
        index_doc(env, svc)
        queue_row(env)
        env.root.rename(env.tmp / "notas-away")  # an unmounted / renamed directory
        await svc.on_delete("notas", env.root / "a.md")
        assert len(env.read("SELECT * FROM docs")) == 1 and len(env.read("SELECT * FROM queue")) == 1
    finally:
        await svc.stop()


@arun
async def test_a_locked_database_is_transient(env, monkeypatch, caplog):
    svc = await started(env)
    try:
        index_doc(env, svc)
        (env.root / "a.md").unlink()
        (env.root / "keep.md").write_text("k", encoding="utf-8")

        def locked(*a, **k):
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(service.store, "delete_doc", locked)
        with caplog.at_level(logging.WARNING, logger="app.search.service"):
            await svc.on_delete("notas", env.root / "a.md")  # must not raise
        assert "database is locked" in caplog.text
        assert len(env.read("SELECT * FROM docs")) == 1
        monkeypatch.undo()
    finally:
        await svc.stop()


# --- reconcile ------------------------------------------------------------------------------------------


@arun
async def test_reconcile_indexes_mail_and_events_and_stamps(env, settings):
    c = db.connect(settings.db_path)
    db.migrate(c)
    with db.transaction(c):
        c.execute(
            "INSERT INTO emails (id, account, uidvalidity, uid, from_addr, from_name, subject, level, reason,"
            " received_at, ingested_at) VALUES (1, 'casa', 1, 1, 'a@x.es', 'Ana', 'Factura luz', 'normal',"
            " 'default', '2026-12-08T10:00:00Z', '2026-12-08T10:01:00Z')"
        )
    c.close()
    pool = db.ConnectionPool(settings.db_path, size=2)
    entered = []

    class Slot:
        async def __aenter__(self):
            entered.append("in")

        async def __aexit__(self, *exc):
            entered.append("out")

    svc = await started(env)
    try:
        result = await svc.reconcile(pool, Slot, env.clock())
        assert result["email"] == {"upserted": 1, "deleted": 0}
        assert result["event"] == {"upserted": 0, "deleted": 0}
        assert entered == ["in", "out"]
        assert env.read("SELECT value FROM meta WHERE key = 'last_reconcile_at'") == [(iso_utc(env.clock()),)]
        again = await svc.reconcile(pool, None, env.clock())
        assert again["email"] == {"upserted": 0, "deleted": 0}
    finally:
        await svc.stop()
        pool.close()


@arun
async def test_reconcile_survives_a_locked_search_db(env, settings, monkeypatch, caplog):
    c = db.connect(settings.db_path)
    db.migrate(c)
    c.close()
    pool = db.ConnectionPool(settings.db_path, size=2)

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(reconcile, "apply", locked)
    svc = await started(env)
    try:
        with caplog.at_level(logging.WARNING, logger="app.search.service"):
            result = await svc.reconcile(pool, None, env.clock())
        assert result.get("locked") is True and "database is locked" in caplog.text
        assert env.read("SELECT * FROM meta WHERE key = 'last_reconcile_at'") == []
    finally:
        await svc.stop()
        pool.close()


# --- limiter --------------------------------------------------------------------------------------------


@arun
async def test_slot_waits_on_its_own_limiter(env, app):
    svc = await started(env)
    try:
        stack = []
        for _ in range(service.SEARCH_POOL_SIZE):
            cm = svc.slot()
            await cm.__aenter__()
            stack.append(cm)
        assert app.state.db_limiter.borrowed_tokens == 0  # the main limiter is untouched
        waiter = asyncio.create_task(svc.slot().__aenter__())
        await asyncio.sleep(0.05)
        assert not waiter.done()
        assert svc._limiter.statistics().tasks_waiting == 1
        await stack.pop().__aexit__(None, None, None)
        await asyncio.wait_for(waiter, 1)
        assert app.state.db_limiter.borrowed_tokens == 0
    finally:
        await svc.stop()


@arun
async def test_callbacks_do_not_touch_the_main_limiter(env, app):
    svc = await started(env)
    try:
        await svc.on_change("notas", env.root / "a.md")
        await svc.drain(env.clock())
        assert app.state.db_limiter.borrowed_tokens == 0
        assert svc._limiter.borrowed_tokens == 0
    finally:
        await svc.stop()


# --- watcher and status ---------------------------------------------------------------------------------


@arun
async def test_watcher_starts_stops_and_follows_available_folders(env, monkeypatch):
    monkeypatch.setattr(service.watcher_module, "DEBOUNCE_MS", 100)
    (env.root / "a.md").unlink()  # the folder is empty: unavailable (an unplugged mount)
    svc = await started(env)
    try:
        assert svc.status().watcher is False
        (env.root / "a.md").write_text("hola", encoding="utf-8")  # the disk is mounted
        await svc.refresh_watcher()
        assert svc.status().watcher is True
        first = svc._watcher_task
        await svc.refresh_watcher()  # nothing changed: same task
        assert svc._watcher_task is first
        (env.root / "a.md").unlink()  # unmounted again
        await svc.refresh_watcher()
        assert svc.status().watcher is False and first.done()
    finally:
        await svc.stop()
    assert svc.status().watcher is False


@arun
async def test_the_real_watcher_feeds_the_queue(env, monkeypatch):
    monkeypatch.setattr(service.watcher_module, "DEBOUNCE_MS", 100)
    svc = await started(env)
    try:
        assert svc.status().watcher is True
        await asyncio.sleep(0.3)
        (env.root / "new.md").write_text("nuevo", encoding="utf-8")
        for _ in range(50):
            await asyncio.sleep(0.1)
            if env.read("SELECT source_id FROM queue"):
                break
        assert ("notas/new.md",) in env.read("SELECT source_id FROM queue")
    finally:
        await svc.stop()


@arun
async def test_status_shape(env):
    svc = env.make()
    pre = svc.status().as_dict()
    assert pre["enabled"] is False and pre["counts"] == {"doc": 0, "email": 0, "event": 0}
    assert pre["folders"] == [] and pre["last_night_run"] is None and pre["watcher"] is False
    await svc.start()
    try:
        index_doc(env, svc)
        queue_row(env)
        d = svc.status().as_dict()
        assert d["enabled"] and d["fts5"] and d["documents_enabled"] and d["indexer_available"]
        assert d["indexer_running"] is None
        assert d["counts"] == {"doc": 1, "email": 0, "event": 0}
        assert d["queue"] == 1 and d["doc_status"]["ok"] == 1
        assert d["folders"] == [
            {"name": "notas", "path": str(env.root), "available": True, "indexed": False, "docs": 1}
        ]
        assert d["full_reindex_pending"] is False and d["last_reconcile_at"] is None
        assert set(d) >= {"last_queue_run", "last_night_run", "truncated"}
    finally:
        await svc.stop()


def test_search_status_is_frozen():
    status = service.SearchStatus(False, False, False, False, None, True, None, ())
    with pytest.raises(dataclasses.FrozenInstanceError):
        status.enabled = True


def test_service_code_never_reads_the_wall_clock():
    assert "datetime.now" not in Path(service.__file__).read_text(encoding="utf-8")
