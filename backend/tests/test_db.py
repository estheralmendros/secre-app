import sqlite3

import pytest

from app import db
from app.search import SEARCH_MIGRATIONS_DIR

TABLES = {
    "context_state",
    "devices",
    "pairing_codes",
    "rule_events",
    "rule_runs",
    "lists",
    "access_log",
    "schedule_state",
    "schema_migrations",
    "emails",
    "email_sync_state",
    "events",
    "calendar_sync_state",
    "calendar_notified",
}


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "x.db")
    db.migrate(c)
    yield c
    c.close()


def _tables(c) -> set[str]:
    return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_pragmas(conn):
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert conn.isolation_level is None


def test_pragmas_on_every_pooled_connection(tmp_path):
    db.connect(tmp_path / "x.db").close()
    pool = db.ConnectionPool(tmp_path / "x.db", size=3)
    with pool.connection() as a, pool.connection() as b, pool.connection() as c:
        for conn in (a, b, c):
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    pool.close()


def test_fresh_db_gets_every_table_of_0001(conn):
    assert _tables(conn) == TABLES | ({"sqlite_sequence"} & _tables(conn))


def test_events_table_comes_from_the_calendar_migration(conn):
    assert "events" in _tables(conn)
    creating = [
        path.name for _, path in db._migrations() if "CREATE TABLE events" in path.read_text(encoding="utf-8")
    ]
    assert creating == ["0003_calendar.sql"]


def test_migrate_twice_applies_nothing_the_second_time(tmp_path):
    c = db.connect(tmp_path / "x.db")
    assert db.migrate(c) == [1, 2, 3, 4]
    assert db.migrate(c) == []
    assert [r[0] for r in c.execute("SELECT version FROM schema_migrations")] == [1, 2, 3, 4]
    assert db.schema_version(c) == 4
    c.close()


def test_creates_parent_directory(tmp_path):
    c = db.connect(tmp_path / "a" / "b" / "x.db")
    db.migrate(c)
    assert (tmp_path / "a" / "b" / "x.db").exists()


def test_transaction_commit_and_rollback(conn):
    with db.transaction(conn):
        conn.execute("INSERT INTO lists VALUES ('vip', 'a')")
    with pytest.raises(RuntimeError), db.transaction(conn):
        conn.execute("INSERT INTO lists VALUES ('vip', 'b')")
        raise RuntimeError("boom")
    assert [r[0] for r in conn.execute("SELECT value FROM lists")] == ["a"]
    assert not conn.in_transaction


def test_transaction_rolls_back_when_commit_fails(tmp_path):
    """A deferred FK violation makes COMMIT itself fail; the transaction must not stay open."""
    c = db.connect(tmp_path / "x.db")
    c.execute("CREATE TABLE p (id INTEGER PRIMARY KEY)")
    c.execute("CREATE TABLE ch (pid INTEGER REFERENCES p(id) DEFERRABLE INITIALLY DEFERRED)")
    with pytest.raises(sqlite3.IntegrityError), db.transaction(c):
        c.execute("INSERT INTO ch VALUES (1)")
    assert not c.in_transaction
    with db.transaction(c):
        c.execute("INSERT INTO p VALUES (1)")
    c.close()


def test_placeholders():
    assert db.placeholders(0) == ""
    assert db.placeholders(3) == "?,?,?"


TS = "2026-12-09T07:00:00Z"


def _device(c, name="pixel", token_hash="h1", revoked=None):
    return c.execute(
        "INSERT INTO devices (name, token_hash, created_at, revoked_at) VALUES (?, ?, ?, ?)",
        (name, token_hash, TS, revoked),
    ).lastrowid


def test_schema_constraints(conn):
    _device(conn)
    with pytest.raises(sqlite3.IntegrityError):  # active names are unique
        _device(conn, token_hash="h2")
    _device(conn, name="old", token_hash="h3", revoked=TS)
    _device(conn, name="old", token_hash="h4", revoked=TS)  # revoked names may repeat
    with pytest.raises(sqlite3.IntegrityError):  # token_hash is unique
        _device(conn, name="other", token_hash="h1")
    with pytest.raises(sqlite3.IntegrityError):  # name length 1..64
        _device(conn, name="", token_hash="h5")
    with pytest.raises(sqlite3.IntegrityError):
        _device(conn, name="x" * 65, token_hash="h6")
    with pytest.raises(sqlite3.IntegrityError):  # run status is a closed set
        eid = conn.execute("INSERT INTO rule_events (event, ts) VALUES ('{}', ?)", (TS,)).lastrowid
        conn.execute(
            "INSERT INTO rule_runs (rule, event_id, status, ts) VALUES ('r', ?, 'bogus', ?)", (eid, TS)
        )
    with pytest.raises(sqlite3.IntegrityError):  # foreign keys are enforced
        conn.execute("INSERT INTO rule_runs (rule, event_id, status, ts) VALUES ('r', 999, 'ok', ?)", (TS,))
    with pytest.raises(sqlite3.IntegrityError):  # lists primary key
        conn.execute("INSERT INTO lists VALUES ('a', 'b')")
        conn.execute("INSERT INTO lists VALUES ('a', 'b')")


def test_expected_indexes_exist(conn):
    idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {
        "ux_devices_active_name",
        "ix_rule_events_ts",
        "ix_rule_runs_rule_id",
        "ix_rule_runs_ts",
        "ix_rule_runs_event_id",
        "ix_access_log_ts",
    } <= idx


def _newest_known() -> int:
    return max(v for v, _ in db._migrations())


def _too_new_db(path):
    c = db.connect(path)
    db.migrate(c)
    c.execute("INSERT INTO schema_migrations VALUES (?, 't')", (_newest_known() + 1,))
    c.close()  # last connection: checkpoints, so the main file holds everything


def test_migrate_refuses_a_newer_schema_and_leaves_the_file_identical(tmp_path):
    path = tmp_path / "new.db"
    _too_new_db(path)
    before = path.read_bytes()
    c = db.connect(path)
    with pytest.raises(db.SchemaTooNewError) as exc:
        db.migrate(c)
    c.close()
    assert path.read_bytes() == before
    newest = _newest_known()
    assert exc.value.found == newest + 1 and exc.value.known == newest
    assert str(exc.value) == (
        f"La base de datos es de una versión más reciente de la app (esquema {newest + 1}, esta versión "
        f"conoce hasta {newest}). Despliega una versión igual o posterior."
    )


def test_migrate_without_schema_migrations_table_means_version_zero(tmp_path):
    c = db.connect(tmp_path / "fresh.db")
    assert db.schema_version(c) == 0
    assert db.migrate(c) == [v for v, _ in db._migrations()]
    assert db.schema_version(c) == _newest_known()
    c.close()


def test_check_schema_file_does_not_touch_a_delete_mode_copy(tmp_path):
    """A restored copy is in rollback-journal mode: the pre-check must not switch it to WAL."""
    path = tmp_path / "copy.db"
    _too_new_db(path)
    c = sqlite3.connect(path)
    c.execute("PRAGMA journal_mode=DELETE")
    c.close()
    before = path.read_bytes()
    with pytest.raises(db.SchemaTooNewError):
        db.check_schema_file(path)
    assert path.read_bytes() == before
    db.check_schema_file(tmp_path / "missing.db")  # no file: nothing to check, nothing created
    assert not (tmp_path / "missing.db").exists()


def test_a_failing_migration_rolls_back_and_is_not_recorded(tmp_path, monkeypatch):
    bad = tmp_path / "mig"
    bad.mkdir()
    (bad / "0001_bad.sql").write_text("CREATE TABLE a (x);\nCREATE TABLE a (x);\n")
    monkeypatch.setattr(db, "MIGRATIONS_DIR", bad)
    c = db.connect(tmp_path / "x.db")
    with pytest.raises(sqlite3.OperationalError):
        db.migrate(c)
    assert not c.in_transaction
    assert db.schema_version(c) == 0
    assert "a" not in {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
    c.close()


def test_migrate_stamps_applied_at_in_utc_format(tmp_path):
    c = db.connect(tmp_path / "x.db")
    db.migrate(c)
    stamp = c.execute("SELECT applied_at FROM schema_migrations").fetchone()[0]
    assert len(stamp) == 20 and stamp.endswith("Z") and stamp[10] == "T"
    c.close()


# --- search.db: the same machinery with its own migrations dir (specs/local-search/prd.md) -------------

SEARCH_OBJECTS = {"docs", "docs_fts", "queue", "meta", "index_runs"}


def test_search_migrations_dir_is_separate_and_has_0001():
    assert SEARCH_MIGRATIONS_DIR != db.MIGRATIONS_DIR
    assert [v for v, _ in db._migrations(SEARCH_MIGRATIONS_DIR)] == [1]
    assert [v for v, _ in db._migrations()] == [1, 2, 3, 4]


def test_migrate_search_db_creates_the_five_objects(tmp_path):
    c = db.connect(tmp_path / "search.db")
    assert db.migrate(c, SEARCH_MIGRATIONS_DIR) == [1]
    assert db.migrate(c, SEARCH_MIGRATIONS_DIR) == []
    assert SEARCH_OBJECTS <= _tables(c)
    assert db.schema_version(c) == 1
    c.close()


def test_migrating_assistant_db_is_unchanged_by_the_search_dir(tmp_path):
    c = db.connect(tmp_path / "x.db")
    assert db.migrate(c) == [1, 2, 3, 4]
    assert not SEARCH_OBJECTS & _tables(c)
    c.close()


def test_search_db_newer_than_known_is_refused(tmp_path):
    path = tmp_path / "search.db"
    c = db.connect(path)
    db.migrate(c, SEARCH_MIGRATIONS_DIR)
    c.execute("INSERT INTO schema_migrations VALUES (99, '2026-12-09T07:00:00Z')")
    with pytest.raises(db.SchemaTooNewError) as exc:
        db.migrate(c, SEARCH_MIGRATIONS_DIR)
    assert (exc.value.found, exc.value.known) == (99, 1)
    c.close()
    with pytest.raises(db.SchemaTooNewError):
        db.check_schema_file(path, migrations_dir=SEARCH_MIGRATIONS_DIR)


@pytest.fixture
def sconn(tmp_path):
    c = db.connect(tmp_path / "search.db")
    db.migrate(c, SEARCH_MIGRATIONS_DIR)
    yield c
    c.close()


def _doc(c, **over):
    row = {"kind": "doc", "source_id": "n/a.md", "root": "n", "path": "a.md", "indexed_at": TS} | over
    c.execute(
        f"INSERT INTO docs ({', '.join(row)}) VALUES ({db.placeholders(len(row))})", tuple(row.values())
    )


def test_docs_defaults_and_unique_kind_source(sconn):
    _doc(sconn)
    r = sconn.execute("SELECT status, truncated, meta_json, title FROM docs").fetchone()
    assert tuple(r) == ("ok", 0, "{}", "")
    with pytest.raises(sqlite3.IntegrityError):
        _doc(sconn)
    _doc(sconn, kind="email", source_id="n/a.md", root=None, path=None)  # same source id, other kind


@pytest.mark.parametrize(
    "over",
    [
        {"kind": "note"},
        {"status": "weird"},
        {"truncated": 2},
        {"root": None},  # doc without a root
        {"path": None},
        {"kind": "email", "source_id": "1"},  # non-doc with root and path
    ],
)
def test_docs_check_constraints(sconn, over):
    with pytest.raises(sqlite3.IntegrityError):
        _doc(sconn, **over)


def test_fts_uses_remove_diacritics_and_index_runs_check(sconn):
    sconn.execute("INSERT INTO docs_fts (rowid, title, content, meta) VALUES (1, 'Reunión', '', '')")
    assert sconn.execute("SELECT rowid FROM docs_fts WHERE docs_fts MATCH 'reunion'").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        sconn.execute("INSERT INTO index_runs (mode, started_at) VALUES ('weekly', ?)", (TS,))
    with pytest.raises(sqlite3.IntegrityError):
        sconn.execute("INSERT INTO index_runs (mode, started_at, outcome) VALUES ('night', ?, 'x')", (TS,))
    sconn.execute("INSERT INTO index_runs (mode, started_at) VALUES ('night', ?)", (TS,))
