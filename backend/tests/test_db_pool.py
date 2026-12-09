"""Reused SQLite connections: pool behaviour (mirrors the finance app's test_db_pool)."""

import sqlite3
import threading
import time

import pytest

from app import db


def test_pool_hands_out_one_connection_per_borrower_and_reuses_it(tmp_path):
    pool = db.ConnectionPool(tmp_path / "x.db", size=2)
    with pool.connection() as a, pool.connection() as b:
        assert a is not b
    with pool.connection() as c:
        assert c in (a, b)
    pool.close()


def test_pool_rolls_back_a_transaction_left_open(tmp_path):
    pool = db.ConnectionPool(tmp_path / "x.db", size=1)
    with pool.connection() as c:
        c.execute("CREATE TABLE t (x)")
    with pool.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT INTO t VALUES (1)")
    with pool.connection() as c:
        assert not c.in_transaction
        assert c.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0
    pool.close()


def test_pool_waits_for_a_free_connection_then_times_out(tmp_path):
    pool = db.ConnectionPool(tmp_path / "x.db", size=1, timeout=0.2)
    with pool.connection():
        with pytest.raises(db.PoolTimeoutError):
            with pool.connection():
                pass
    released = threading.Event()

    def hold():
        with pool.connection():
            released.wait(1)

    t = threading.Thread(target=hold)
    t.start()
    released.set()
    t.join()
    with pool.connection() as c:  # the slot is free again
        assert c.execute("SELECT 1").fetchone()[0] == 1
    pool.close()


def test_pool_sees_writes_from_other_connections(tmp_path):
    """Pooled connections are in autocommit: every request reads the latest committed data."""
    path = tmp_path / "x.db"
    pool = db.ConnectionPool(path, size=1)
    with pool.connection() as c:
        c.execute("CREATE TABLE t (x)")
        c.execute("INSERT INTO t VALUES (1), (2)")
    other = db.connect(path)
    with db.transaction(other):
        other.execute("INSERT INTO t VALUES (3)")
    other.close()
    with pool.connection() as c:
        assert c.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3
    pool.close()


def test_closed_pool_closes_its_connections(tmp_path):
    pool = db.ConnectionPool(tmp_path / "x.db", size=2)
    with pool.connection() as c:
        pass
    pool.close()
    with pytest.raises(sqlite3.ProgrammingError):
        c.execute("SELECT 1")


# ---- review round 2 ------------------------------------------------------------------------------------


def test_a_cursor_kept_alive_across_release_does_not_leave_a_stale_snapshot(tmp_path):
    """An unfinished SELECT kept alive past the borrow held a read snapshot: the next borrower read stale
    data and could not write. Release closes the borrow's live cursors (only that resets the statement)."""
    path = tmp_path / "x.db"
    pool = db.ConnectionPool(path, size=1)
    with pool.connection() as c:
        c.execute("CREATE TABLE t (x)")
        c.execute("INSERT INTO t VALUES (1), (2)")
        kept = c.execute("SELECT x FROM t ORDER BY x")
        assert kept.fetchone()[0] == 1  # unfinished, and still referenced after the borrow
        kept_explicit = c.cursor()
        kept_explicit.execute("SELECT x FROM t")
        kept_explicit.fetchone()
    other = db.connect(path)
    with db.transaction(other):
        other.execute("INSERT INTO t VALUES (3)")
    other.close()
    with pool.connection() as c:
        assert c.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3
        with db.transaction(c):  # no lingering read lock: BEGIN IMMEDIATE succeeds
            c.execute("INSERT INTO t VALUES (4)")
    with pytest.raises(sqlite3.ProgrammingError):  # the borrow's cursor was closed, loudly
        kept.fetchone()
    pool.close()


class _FailingRollback:
    """A connection proxy whose ROLLBACK fails (an I/O error or busy at release time)."""

    def __init__(self, conn):
        self._conn = conn
        self.closed = False

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def execute(self, sql, *args):
        if sql == "ROLLBACK":
            raise sqlite3.OperationalError("disk I/O error")
        return self._conn.execute(sql, *args)

    def close(self):
        self.closed = True
        self._conn.close()


def test_failed_rollback_on_release_drops_the_connection_and_keeps_the_original_error(tmp_path, monkeypatch):
    real_connect = db.connect
    made = []

    def connect(path):
        made.append(_FailingRollback(real_connect(path)))
        return made[-1]

    monkeypatch.setattr(db, "connect", connect)
    pool = db.ConnectionPool(tmp_path / "x.db", size=1)
    with pytest.raises(KeyError, match="borrower"):
        with pool.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            raise KeyError("borrower")
    assert made[0].closed
    assert made[0] not in pool._all
    with pool.connection() as c:  # a fresh connection, and the write lock is free again
        assert c is made[1]
        with db.transaction(c):
            c.execute("CREATE TABLE t (x)")
    pool.close()


def test_failed_rollback_without_a_borrower_error_is_not_raised(tmp_path, monkeypatch):
    real_connect = db.connect
    monkeypatch.setattr(db, "connect", lambda path: _FailingRollback(real_connect(path)))
    pool = db.ConnectionPool(tmp_path / "x.db", size=1)
    with pool.connection() as c:
        c.execute("BEGIN IMMEDIATE")
    assert pool._all == []
    pool.close()


def test_closed_pool_refuses_borrows_and_closes_late_releases(tmp_path):
    pool = db.ConnectionPool(tmp_path / "x.db", size=2)
    with pool.connection() as idle:
        pass
    with pool.connection() as late:
        pool.close()
        assert late.execute("SELECT 1").fetchone()[0] == 1  # a borrowed connection is not pulled away
    with pytest.raises(sqlite3.ProgrammingError):
        late.execute("SELECT 1")  # closed when released into the closed pool
    with pytest.raises(sqlite3.ProgrammingError):
        idle.execute("SELECT 1")
    assert pool.closed
    with pytest.raises(db.PoolClosedError):
        with pool.connection():
            pass


def test_connections_limit_the_wal_size(tmp_path):
    c = db.connect(tmp_path / "x.db")
    assert c.execute("PRAGMA journal_size_limit").fetchone()[0] == 64 * 1024 * 1024
    c.close()


def test_threaded_borrowers_beyond_the_pool_size(tmp_path):
    size, n = 3, 12
    path = tmp_path / "x.db"
    # As in the app (create_app migrates first): concurrent WAL conversion of a brand-new file can
    # return "database is locked" without the busy handler on SQLite 3.40.
    db.connect(path).close()
    pool = db.ConnectionPool(path, size=size)
    barrier = threading.Barrier(n)
    errors, active, peak = [], [0], [0]
    lock = threading.Lock()

    def work():
        try:
            barrier.wait()
            with pool.connection() as c:
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                assert c.execute("SELECT 1").fetchone()[0] == 1
                time.sleep(0.02)
                with lock:
                    active[0] -= 1
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=work) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert peak[0] <= size
    assert len(pool._all) <= size
    pool.close()
