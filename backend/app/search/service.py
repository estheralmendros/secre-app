"""SearchService (specs/local-search/prd3.md section 5): the search.db pool, the watcher and the single
indexer subprocess.

Invariants:
- ``slot()`` is the search pool's own async limiter (``SEARCH_POOL_SIZE`` tokens). Every search.db borrow
  waits on it **before** entering a worker thread; never on the main ``db_limiter`` (8 tokens, one per main
  connection), whose holders would otherwise compete for 4 search connections and block worker threads.
  Reconcile takes both, one after the other (main ``db_slot`` for the assistant.db read, then ``slot()``).
- ``drain``/``night`` return ``None`` once ``stop()`` began, so no indexer is spawned while shutting down.
- One indexer at a time (``_lock``, released by the task that awaits the process).
- A locked search.db is transient for the service's writers: warn and retry at the next event or job.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import sqlite3
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio

from app import db
from app.db import ConnectionPool, SchemaTooNewError
from app.search import reconcile, scanner, store
from app.search import watcher as watcher_module
from app.search.config import Folder, SearchConfig
from app.timeutil import iso_utc

log = logging.getLogger(__name__)

SEARCH_POOL_SIZE = 4
KILL_TIMEOUT_S = 10.0  # SIGTERM -> SIGKILL grace in stop()
QUEUE_TIMEOUT_S = 600.0  # a queue run is short; night/full have no timeout
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
Spawn = Callable[..., Awaitable[Any]]


@dataclass(frozen=True)
class SearchStatus:
    enabled: bool
    fts5: bool
    documents_enabled: bool
    watcher: bool
    indexer_running: str | None
    indexer_available: bool
    counts: dict | None  # store.status_counts (None until the service is enabled)
    folders: tuple[dict, ...]

    @classmethod
    def disabled(cls) -> SearchStatus:
        return cls(
            enabled=False,
            fts5=False,
            documents_enabled=False,
            watcher=False,
            indexer_running=None,
            indexer_available=False,
            counts=None,
            folders=(),
        )

    def as_dict(self) -> dict:
        c = self.counts
        by_kind = c["by_kind"] if c else {"doc": 0, "email": 0, "event": 0}
        runs = c["last_runs"] if c else {}
        night = [r for r in (runs.get("night"), runs.get("full")) if r]
        return {
            "enabled": self.enabled,
            "fts5": self.fts5,
            "documents_enabled": self.documents_enabled,
            "watcher": self.watcher,
            "indexer_running": self.indexer_running,
            "indexer_available": self.indexer_available,
            "counts": dict(by_kind),
            "doc_status": dict(c["doc_status"])
            if c
            else {"ok": 0, "name_only": 0, "too_large": 0, "error": 0},
            "truncated": c["truncated"] if c else 0,
            "queue": c["queue"] if c else 0,
            "folders": [dict(f) for f in self.folders],
            "last_night_run": max(night, key=lambda r: r["id"]) if night else None,
            "last_queue_run": runs.get("queue"),
            "last_reconcile_at": c["last_reconcile_at"] if c else None,
            "full_reindex_pending": bool(c["full_reindex"] or c["reindex_now"]) if c else False,
        }


def _is_locked(exc: sqlite3.OperationalError) -> bool:
    return "locked" in str(exc).lower()


class SearchService:
    def __init__(
        self,
        config: SearchConfig | None,
        *,
        db_path: Path,
        config_path: Path | None,
        clock,
        spawn: Spawn | None = None,
    ):
        self.config = config
        self.documents_enabled = config is not None
        self.enabled = False
        self.pool: ConnectionPool | None = None
        self._db_path = db_path
        self._config_path = config_path
        self._clock = clock
        self._spawn = spawn or asyncio.create_subprocess_exec
        self._fts5 = False
        self._limiter: anyio.CapacityLimiter | None = None
        self._stopping = False
        self._lock = asyncio.Lock()
        self._proc: Any = None
        self._mode: str | None = None
        self._proc_task: asyncio.Task | None = None
        self._indexer_available = True
        self._refused = False
        self._watcher_task: asyncio.Task | None = None
        self._watcher_stop: asyncio.Event | None = None
        self._watched: frozenset[str] = frozenset()

    # --- lifecycle ------------------------------------------------------------------------------------

    async def start(self) -> None:
        pool = await asyncio.to_thread(self._open)
        if pool is None:
            return
        self.pool = pool
        self._limiter = anyio.CapacityLimiter(SEARCH_POOL_SIZE)
        self.enabled = True
        if self.documents_enabled:
            await self.refresh_watcher()

    def _open(self) -> ConnectionPool | None:
        self._fts5 = store.fts5_available()
        if not self._fts5:
            log.error("search disabled: SQLite has no FTS5")
            return None
        try:
            conn = store.open_search_db(self._db_path)
        except (SchemaTooNewError, sqlite3.DatabaseError, OSError) as exc:
            log.error("search disabled: %s: %s", type(exc).__name__, exc)
            return None
        try:
            with db.transaction(conn):  # left by a SIGKILL or a power loss
                conn.execute(
                    "UPDATE index_runs SET outcome = 'interrupted', finished_at = ? "
                    "WHERE finished_at IS NULL",
                    (iso_utc(self._clock()),),
                )
        except (sqlite3.DatabaseError, OSError) as exc:
            log.error("search disabled: %s: %s", type(exc).__name__, exc)
            return None
        finally:
            conn.close()
        return ConnectionPool(self._db_path, size=SEARCH_POOL_SIZE)

    async def stop(self) -> None:
        self._stopping = True
        await self._stop_watcher()
        task, proc = self._proc_task, self._proc
        if task is not None and not task.done():
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
            done, _ = await asyncio.wait({task}, timeout=KILL_TIMEOUT_S)
            if not done and proc is not None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            await asyncio.wait({task}, timeout=KILL_TIMEOUT_S)
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self.enabled = False
        if self.pool is not None:
            self.pool.close()

    # --- search.db access -----------------------------------------------------------------------------

    @contextlib.asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        """Wait for a free search.db connection in async code, before any worker thread is used (same
        acquire-on-behalf/timeout pattern as ``api.deps.db_slot``, on this service's own limiter)."""
        limiter = self._limiter
        if limiter is None or self.pool is None:
            raise RuntimeError("search is not started")
        token = object()
        try:
            with anyio.fail_after(self.pool.timeout):
                await limiter.acquire_on_behalf_of(token)
        except TimeoutError:
            raise db.PoolTimeoutError("Todas las conexiones a la base de búsqueda están ocupadas") from None
        try:
            yield
        finally:
            limiter.release_on_behalf_of(token)

    def _borrow(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        with self.pool.connection() as conn:
            return fn(conn)

    async def run_read(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        async with self.slot():
            return await asyncio.to_thread(self._borrow, fn)

    async def _run_transient(self, fn: Callable[[sqlite3.Connection], Any], what: str) -> tuple[bool, Any]:
        """(ok, value); a locked database is logged and reported as not ok, never raised."""
        try:
            return True, await self.run_read(fn)
        except sqlite3.OperationalError as exc:
            if not _is_locked(exc):
                raise
            log.warning("search %s skipped: %s (retry later)", what, exc)
            return False, None

    # --- watcher --------------------------------------------------------------------------------------

    def _available(self) -> list[Folder]:
        return [f for f in self.config.folders if scanner.root_available(f)]

    async def refresh_watcher(self) -> None:
        """Start the watcher over the available folders; restart it when that set changed."""
        if not self.documents_enabled or self._stopping:
            return
        roots = await asyncio.to_thread(self._available)
        names = frozenset(f.name for f in roots)
        if names == self._watched and self._watcher_task is not None:
            if not self._watcher_task.done():
                return
            log.warning("search watcher restarted: the previous task had ended")
        await self._stop_watcher()
        self._watched = names
        if not roots:
            return
        self._watcher_stop = stop = asyncio.Event()
        fw = watcher_module.FolderWatcher(self.config, self.on_change, self.on_delete)
        self._watcher_task = asyncio.create_task(fw.run(roots, stop))

    async def _stop_watcher(self) -> None:
        task, stop = self._watcher_task, self._watcher_stop
        self._watcher_task = self._watcher_stop = None
        self._watched = frozenset()
        if task is None:
            return
        stop.set()
        done, _ = await asyncio.wait({task}, timeout=5)
        if not done:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def on_change(self, folder_name: str, path: Path) -> None:
        folder = self.config.folder(folder_name) if self.config else None
        if folder is None or not self.enabled or self._stopping:
            return
        extensions, live_max = self.config.extensions, self.config.limits.live_max_mb * 2**20
        entry = await asyncio.to_thread(scanner.entry_for, folder, Path(path), extensions)
        if entry is None or entry.size > live_max:
            return  # the night run decides
        queued_at = iso_utc(self._clock())

        def write(conn: sqlite3.Connection) -> None:
            with db.transaction(conn):
                conn.execute(
                    "INSERT INTO queue (source_id, root, path, queued_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(source_id) DO UPDATE SET queued_at = excluded.queued_at",
                    (entry.source_id, folder.name, entry.rel, queued_at),
                )

        await self._run_transient(write, "queue write")

    async def on_delete(self, folder_name: str, path: Path) -> None:
        folder = self.config.folder(folder_name) if self.config else None
        if folder is None or not self.enabled or self._stopping:
            return
        path = Path(path)
        try:
            rel = path.relative_to(folder.path).as_posix()
        except ValueError:
            return

        def gone() -> bool:  # a vanished folder (unmount) deletes nothing
            return scanner.root_available(folder) and not os.path.lexists(path)

        if not await asyncio.to_thread(gone):
            return
        source_id = f"{folder.name}/{rel}"

        def write(conn: sqlite3.Connection) -> None:
            with db.transaction(conn):
                store.delete_doc(conn, "doc", source_id)
                conn.execute("DELETE FROM queue WHERE source_id = ?", (source_id,))

        await self._run_transient(write, "delete")

    # --- reconcile ------------------------------------------------------------------------------------

    async def reconcile(self, main_pool: ConnectionPool, db_slot, now) -> dict:
        def read():
            with main_pool.connection() as conn:
                return reconcile.read_sources(conn)

        async with db_slot() if db_slot is not None else contextlib.nullcontext():
            emails, events = await asyncio.to_thread(read)
        result: dict = {}
        for kind, rows in (("email", emails), ("event", events)):
            ok, stats = await self._run_transient(
                lambda c, k=kind, r=rows: reconcile.apply(c, k, r, now), kind
            )
            if not ok:
                result["locked"] = True
                return result
            result[kind] = stats
        ok, _ = await self._run_transient(lambda c: reconcile.mark_reconciled(c, now), "reconcile stamp")
        if not ok:
            result["locked"] = True
        return result

    # --- indexer subprocess ---------------------------------------------------------------------------

    async def drain(self, now) -> str | None:
        """Queue job body: ``full`` when ``reindex_now`` is set, else ``queue`` when rows wait."""
        if self._stopping or not self.enabled or self._lock.locked():
            return None
        if not self.documents_enabled:
            ok, flag = await self._run_transient(
                lambda c: store.get_meta(c, "reindex_now") == "1", "reindex flag"
            )
            if ok and flag:
                await self._run_transient(lambda c: self._clear_flag(c), "reindex flag")
            return None

        def read(conn: sqlite3.Connection) -> tuple[bool, int]:
            flag = store.get_meta(conn, "reindex_now") == "1"
            return flag, conn.execute("SELECT COUNT(*) FROM queue").fetchone()[0]

        ok, state = await self._run_transient(read, "drain")
        if not ok:
            return None
        flag, queued = state
        if flag:
            launched = await self._launch("full", wait=False)
            if launched:
                await self._run_transient(lambda c: self._clear_flag(c), "reindex flag")
            return launched
        if queued:
            return await self._launch("queue", wait=False)
        return None

    @staticmethod
    def _clear_flag(conn: sqlite3.Connection) -> None:
        with db.transaction(conn):
            store.set_meta(conn, "reindex_now", None)

    async def night(self, now) -> str | None:
        """Night job body: waits for a running queue drain, then starts ``night``."""
        if self._stopping or not self.enabled or not self.documents_enabled:
            return None
        return await self._launch("night", wait=True)

    def _argv(self, mode: str) -> list[str]:
        argv = [sys.executable, "-m", "app.search.indexer", mode]
        argv += ["--config", str(self._config_path), "--db", str(self._db_path)]
        argv += ["--config-sha256", self.config.source_sha256]
        prefix: list[str] = []
        if shutil.which("ionice") and shutil.which("nice"):
            prefix = ["ionice", "-c", "3", "nice", "-n", "19"]
        return prefix + argv

    async def _launch(self, mode: str, *, wait: bool) -> str | None:
        if not self._indexer_available or self._refused or self._config_path is None:
            return None
        if not wait and self._lock.locked():
            return None
        await self._lock.acquire()
        try:
            if self._stopping or self._refused:
                self._lock.release()
                return None
            try:
                proc = await self._spawn(
                    *self._argv(mode), cwd=str(BACKEND_DIR), stdin=asyncio.subprocess.DEVNULL
                )
            except NotImplementedError:
                self._indexer_available = False
                log.warning("search indexer unavailable on this event loop")
                self._lock.release()
                return None
        except BaseException:
            if self._lock.locked():
                self._lock.release()
            raise
        self._proc, self._mode = proc, mode
        timeout = QUEUE_TIMEOUT_S if mode == "queue" else None
        self._proc_task = asyncio.create_task(self._await_exit(proc, mode, timeout))
        return mode

    async def _await_exit(self, proc: Any, mode: str, timeout: float | None) -> None:
        try:
            try:
                code = await asyncio.wait_for(proc.wait(), timeout)
            except TimeoutError:
                log.warning("search indexer %s timed out", mode)
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    code = await asyncio.wait_for(proc.wait(), KILL_TIMEOUT_S)
                except TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    code = await proc.wait()
            if code == 3:
                if not self._refused:
                    self._refused = True
                    log.warning("search indexer refused: search.yml changed, restart the service")
            elif code and not (code == -15 and self._stopping):
                log.warning("search indexer %s exited %s", mode, code)
        finally:
            self._proc = self._mode = None
            self._lock.release()

    # --- status ---------------------------------------------------------------------------------------

    def status(self) -> SearchStatus:
        """Blocking (one short search.db read, a stat per folder): call it in a thread under ``slot()``."""
        counts: dict | None = None
        folders: list[dict] = []
        if self.enabled and self.pool is not None:
            try:
                counts = self._borrow(store.status_counts)
            except db.PoolClosedError:
                counts = None
        if counts is not None and self.config is not None:
            indexed = set(counts["indexed_roots"])
            for f in self.config.folders:
                folders.append(
                    {
                        "name": f.name,
                        "path": str(f.path),
                        "available": scanner.root_available(f),
                        "indexed": f.name in indexed,
                        "docs": counts["by_root"].get(f.name, 0),
                    }
                )
        return SearchStatus(
            enabled=self.enabled,
            fts5=self._fts5,
            documents_enabled=self.documents_enabled,
            watcher=self._watcher_task is not None and not self._watcher_task.done(),
            indexer_running=self._mode,
            indexer_available=self._indexer_available,
            counts=counts,
            folders=tuple(folders),
        )
