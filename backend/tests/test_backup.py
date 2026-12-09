import dataclasses
import datetime as dt
import sqlite3
import threading

import pytest

from app import backup, db
from tests.backup_helpers import install_fake_age

NOW = dt.datetime(2026, 12, 9, 2, 30, tzinfo=dt.UTC)


@pytest.fixture
def setup(settings, tmp_path, monkeypatch):
    """Settings with a configured backup dir, a populated DB, a rules dir and a fake age on PATH."""
    conn = db.connect(settings.db_path)
    db.migrate(conn)
    conn.execute("INSERT INTO lists (name, value) VALUES ('vip', 'ana@example.com')")
    conn.close()
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    (settings.rules_dir / "a.yml").write_text("id: a\n", encoding="utf-8")
    install_fake_age(tmp_path, monkeypatch)
    disk = tmp_path / "disk"
    disk.mkdir()
    s = dataclasses.replace(settings, backup_dir=disk, backup_recipient="age1recipient")
    return s


def other_disk(path):
    return 1 if path.name == "disk" else 2  # the backup dir is on another "filesystem"


def run(s, now=NOW, **kw):
    return backup.run_backup(s, now, st_dev=other_disk, **kw)


def test_unset_dir_or_recipient_raises_and_writes_nothing(setup, settings, tmp_path):
    for s in (
        dataclasses.replace(setup, backup_dir=None),
        dataclasses.replace(setup, backup_recipient=""),
    ):
        with pytest.raises(backup.BackupError):
            run(s)
    assert list(setup.backup_dir.iterdir()) == []


def test_same_filesystem_or_missing_dir_raises_and_writes_nothing(setup, tmp_path):
    with pytest.raises(backup.BackupError, match="missing or not mounted"):
        backup.run_backup(setup, NOW, st_dev=lambda p: 7)
    gone = dataclasses.replace(setup, backup_dir=tmp_path / "nope")
    with pytest.raises(backup.BackupError, match="missing or not mounted"):
        run(gone)
    assert not (tmp_path / "nope").exists()
    assert list(setup.backup_dir.iterdir()) == []


def test_snapshot_exists_only_under_staging_during_the_run(setup, monkeypatch, tmp_path):
    log = tmp_path / "age.log"
    monkeypatch.setenv("FAKE_AGE_LOG", str(log))
    monkeypatch.setenv("FAKE_AGE_WATCH", str(setup.backup_dir / ".staging"))
    before = sorted(p.name for p in setup.db_path.parent.iterdir())
    run(setup)
    assert "backup-20261209T023000Z.db" in log.read_text(encoding="utf-8")
    assert not [p for p in setup.db_path.parent.iterdir() if p.name.startswith("backup-")]
    assert not any(p.suffix == ".tmp" for p in setup.db_path.parent.iterdir())
    assert {p.name for p in setup.db_path.parent.iterdir()} >= set(before) - {
        "assistant.db-wal",
        "assistant.db-shm",
    }
    assert [p.name for p in (setup.backup_dir / ".staging").iterdir()] == [".lock"]


def test_run_produces_one_archive_with_db_and_rules(setup):
    path = run(setup)
    assert path == setup.backup_dir / "assistant-20261209T023000Z.tar.age"
    assert sorted(p.name for p in setup.backup_dir.iterdir() if p.is_file()) == [path.name]
    data = path.read_bytes()
    assert data.startswith(b"AGE:age1recipient\n")
    assert b"assistant.db" in data and b"rules/a.yml" in data


def test_fifteenth_run_leaves_14_and_cleans_partials(setup):
    (setup.backup_dir / "assistant-20200101T000000Z.tar.age.partial").write_bytes(b"x")
    for i in range(15):
        run(setup, NOW + dt.timedelta(days=i))
    names = sorted(p.name for p in setup.backup_dir.glob("assistant-*"))
    assert len(names) == 14
    assert names[0] == "assistant-20261210T023000Z.tar.age"  # the oldest run was dropped
    assert not list(setup.backup_dir.glob("*.partial"))


def test_age_failure_raises_and_leaves_no_files(setup, monkeypatch):
    monkeypatch.setenv("FAKE_AGE_FAIL", "1")
    with pytest.raises(backup.BackupError, match="age failed"):
        run(setup)
    assert [p.name for p in setup.backup_dir.iterdir()] == [".staging"]
    assert [p.name for p in (setup.backup_dir / ".staging").iterdir()] == [".lock"]


def test_missing_age_binary(setup, monkeypatch):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(backup.BackupError, match="age is not installed"):
        run(setup)


def test_stale_staging_files_are_removed(setup):
    staging = setup.backup_dir / ".staging"
    staging.mkdir()
    (staging / "backup-old.db").write_bytes(b"old")
    run(setup)
    assert [p.name for p in staging.iterdir()] == [".lock"]


def test_unwritable_dir_is_reported(setup, monkeypatch):
    def deny(self, *a, **kw):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(type(setup.backup_dir), "mkdir", deny)
    with pytest.raises(backup.BackupError, match="not writable by the service"):
        run(setup)


def test_concurrent_run_waits_then_gives_up(setup):
    staging = setup.backup_dir / ".staging"
    staging.mkdir()
    holder_ready, release = threading.Event(), threading.Event()

    def hold():
        with backup._exclusive_lock(staging / ".lock", 1, 0.01):
            holder_ready.set()
            release.wait(10)

    t = threading.Thread(target=hold)
    t.start()
    try:
        assert holder_ready.wait(5)
        with pytest.raises(backup.BackupError, match="another backup is running"):
            run(setup, lock_wait_s=0.2, lock_poll_s=0.02)
        assert (staging / ".lock").exists()
    finally:
        release.set()
        t.join()
    assert run(setup).exists()  # the lock was released


def test_snapshot_is_consistent_and_atomic(setup, tmp_path):
    dest = tmp_path / "out" / "copy.db"
    backup.snapshot(setup.db_path, dest)
    assert sqlite3.connect(dest).execute("SELECT value FROM lists").fetchall() == [("ana@example.com",)]
    assert not dest.with_name("copy.db.tmp").exists()
    with pytest.raises(FileNotFoundError):
        backup.snapshot(tmp_path / "missing.db", tmp_path / "x.db")
    assert not (tmp_path / "missing.db").exists()
