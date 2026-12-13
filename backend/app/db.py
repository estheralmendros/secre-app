"""SQLite access: connections, pool, numbered SQL migrations, write transactions (mirrors the finance app)."""

from __future__ import annotations

import contextlib
import logging
import queue
import re
import sqlite3
import threading
import weakref
from collections.abc import Iterator
from pathlib import Path

from app.timeutil import iso_utc, utcnow

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_RE = re.compile(r"^(\d{4})_[\w-]+\.sql$")
log = logging.getLogger(__name__)


WAL_SIZE_LIMIT = 64 * 1024 * 1024  # bytes the -wal file is truncated to after a checkpoint


class TrackedConnection(sqlite3.Connection):
    """A connection that remembers its live cursors, so the pool can close them on release.

    An unfinished SELECT cursor keeps its statement active, and with it a read snapshot: neither
    ``ROLLBACK`` nor ``BEGIN``/``ROLLBACK`` ends it (``in_transaction`` stays False), only resetting the
    statement does, i.e. ``Cursor.close()``. ``execute``/``executemany`` are overridden because the C
    implementations create their cursor without going through ``cursor()``."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cursors: weakref.WeakSet[sqlite3.Cursor] = weakref.WeakSet()

    def cursor(self, factory=sqlite3.Cursor):  # type: ignore[override]
        cur = super().cursor(factory)
        self._cursors.add(cur)
        return cur

    def execute(self, sql, parameters=(), /):  # type: ignore[override]
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, parameters, /):  # type: ignore[override]
        return self.cursor().executemany(sql, parameters)

    def close_cursors(self) -> None:
        for cur in list(self._cursors):
            cur.close()


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        path, isolation_level=None, check_same_thread=False, timeout=5.0, factory=TrackedConnection
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    # Pooled connections never all close, so the -wal file is never removed: cap what it keeps.
    conn.execute(f"PRAGMA journal_size_limit={WAL_SIZE_LIMIT}")
    return conn


class PoolTimeoutError(RuntimeError):
    """No pooled connection became free in time (every connection is busy)."""


class PoolClosedError(RuntimeError):
    """The pool was closed (app shutdown); a new lifespan opens a new pool."""


class ConnectionPool:
    """A fixed set of reused connections for request handling.

    Opening and closing a connection per request deadlocked the server on macOS (Homebrew SQLite 3.51.1:
    concurrent unixOpen/findReusableFd and sqlite3WalClose/unixLock wait forever on the file's lock mutex).
    Connections are opened lazily, up to ``size``, and closed by ``close()`` at shutdown. A borrower gets a
    connection to itself (no two threads use one at the same time). Connections are in autocommit mode
    (``isolation_level=None``), so every statement reads the latest committed data.

    Invariant: **no cursor may outlive the borrow.** On release the pool closes every cursor of the borrow
    that is still alive (an unfinished SELECT would otherwise keep a stale read snapshot and block
    ``BEGIN IMMEDIATE`` for the next borrower; using such a cursor afterwards raises ProgrammingError) and
    rolls back a transaction left open. If that cleanup fails, the connection is closed and dropped (a new
    one is opened on demand) and the borrower's own exception, if any, is the one that propagates.

    ``connection()`` blocks the calling thread while all connections are busy (up to ``timeout``). In the
    app, requests wait for the async limiter on ``app.state`` (``app.api.deps.db_slot``, same size) before
    entering a worker thread, so this wait never happens there; it is only a safety net."""

    def __init__(self, path: str | Path, size: int = 8, timeout: float = 30.0):
        self._path = path
        self.size = size
        self.timeout = timeout
        self._slots = threading.BoundedSemaphore(size)
        self._idle: queue.LifoQueue[sqlite3.Connection] = queue.LifoQueue()
        self._lock = threading.Lock()
        self._all: list[sqlite3.Connection] = []
        self.closed = False

    @contextlib.contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        if self.closed:
            raise PoolClosedError("La base de datos se está cerrando")
        if not self._slots.acquire(timeout=self.timeout):
            raise PoolTimeoutError("Todas las conexiones a la base de datos están ocupadas")
        try:
            try:
                conn = self._idle.get_nowait()
            except queue.Empty:
                conn = connect(self._path)
                with self._lock:
                    self._all.append(conn)
            try:
                yield conn
            finally:
                self._release(conn)
        finally:
            self._slots.release()

    def _release(self, conn: sqlite3.Connection) -> None:
        try:
            if isinstance(conn, TrackedConnection):
                conn.close_cursors()
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        except sqlite3.Error:
            log.warning("discarding a pooled connection that could not be reset", exc_info=True)
            self._discard(conn)
            return
        with self._lock:
            if not self.closed:
                self._idle.put(conn)
                return
        self._discard(conn)

    def _discard(self, conn: sqlite3.Connection) -> None:
        with self._lock:
            if conn in self._all:
                self._all.remove(conn)
        with contextlib.suppress(sqlite3.Error):
            conn.close()

    def close(self) -> None:
        """Close the idle connections; borrowed ones are closed when released. Later borrows raise."""
        with self._lock:
            self.closed = True
            idle = []
            while True:
                try:
                    idle.append(self._idle.get_nowait())
                except queue.Empty:
                    break
            for conn in idle:
                self._all.remove(conn)
        for conn in idle:
            conn.close()


def placeholders(n: int) -> str:
    """``"?,?,…"`` with ``n`` marks for an ``IN (…)`` list (empty string for 0)."""
    return ",".join("?" * n)


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE on enter, COMMIT on success, ROLLBACK on any exception (also a failed COMMIT,
    e.g. a deferred constraint, which would otherwise leave the transaction open)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _migrations(directory: Path | None = None) -> list[tuple[int, Path]]:
    # None = MIGRATIONS_DIR, looked up at call time (tests patch it)
    out = []
    for p in sorted((directory or MIGRATIONS_DIR).iterdir()):
        m = _MIGRATION_RE.match(p.name)
        if m:
            out.append((int(m.group(1)), p))
    return out


class SchemaTooNewError(Exception):
    """The DB was written by a newer app version: never migrate or serve it."""

    def __init__(self, found: int, known: int):
        self.found = found
        self.known = known
        super().__init__(
            f"La base de datos es de una versión más reciente de la app (esquema {found}, esta versión "
            f"conoce hasta {known}). Despliega una versión igual o posterior."
        )


def schema_version(conn: sqlite3.Connection) -> int:
    """MAX(version) in schema_migrations; 0 when the table does not exist yet (fresh DB)."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not exists:
        return 0
    return conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]


def _check_version(conn: sqlite3.Connection, migrations_dir: Path | None = None) -> None:
    known = max((v for v, _ in _migrations(migrations_dir)), default=0)
    found = schema_version(conn)
    if found > known:
        raise SchemaTooNewError(found, known)


def check_schema_file(path: str | Path, migrations_dir: Path | None = None) -> None:
    """Raise SchemaTooNewError before connect() touches the file (connect() switches it to WAL).

    Uses a plain read-only-by-usage connection; a missing file is fine (nothing to check)."""
    path = Path(path)
    if not path.exists():
        return
    conn = sqlite3.connect(path)
    try:
        _check_version(conn, migrations_dir)
    finally:
        conn.close()


def migrate(conn: sqlite3.Connection, migrations_dir: Path | None = None) -> list[int]:
    """Apply pending migrations in order, each in its own transaction. Returns applied versions.

    Raises SchemaTooNewError, without changing anything, if the DB is newer than the code."""
    _check_version(conn, migrations_dir)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for version, path in _migrations(migrations_dir):
        if version in done:
            continue
        now = iso_utc(utcnow())
        script = (
            f"BEGIN IMMEDIATE;\n{path.read_text(encoding='utf-8')}\n"
            f"INSERT INTO schema_migrations (version, applied_at) VALUES ({version}, '{now}');\nCOMMIT;"
        )
        try:
            conn.executescript(script)
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        applied.append(version)
    return applied
