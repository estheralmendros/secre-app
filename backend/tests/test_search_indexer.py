"""indexer.py: index_file, run_night, run_queue, main() (prd3 section 2)."""

from __future__ import annotations

import datetime as dt
import errno
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app import db
from app.search import config as search_config
from app.search import indexer, scanner
from app.search.config import DEFAULT_EXTENSIONS, DEFAULT_NIGHT_CRON, Folder, Limits, SearchConfig
from app.search.extract import ExtractError, ExtractTimeout
from app.search.query import parse_query
from app.search.store import get_meta, search, set_meta
from app.timeutil import iso_utc
from tests.search_fixtures import make_docx, make_pdf, search_db

BACKEND = Path(__file__).resolve().parent.parent
T0 = dt.datetime(2026, 12, 9, 7, 0, 0, tzinfo=dt.UTC)


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> dt.datetime:
        self.t += dt.timedelta(seconds=1)
        return self.t


@pytest.fixture(autouse=True)
def _posix_paths(monkeypatch):
    monkeypatch.setattr(search_config, "_well_formed", lambda path: True)
    scanner._forbidden_logged.clear()


@pytest.fixture
def sconn(tmp_path):
    c = search_db(tmp_path)
    yield c
    c.close()


@pytest.fixture
def spy(monkeypatch):
    """Records the names of the files ``extract`` is called for."""
    calls: list[str] = []
    real = indexer.extract

    def wrapper(path, kind, limits):
        calls.append(Path(path).name)
        return real(path, kind, limits)

    monkeypatch.setattr(indexer, "extract", wrapper)
    return calls


def make_config(*folders: Folder, **limits) -> SearchConfig:
    return SearchConfig(
        folders=tuple(folders),
        extensions=frozenset(DEFAULT_EXTENSIONS),
        limits=Limits(**limits),
        night_cron=DEFAULT_NIGHT_CRON,
        source_sha256="sha",
    )


def write(path: Path, text: str = "texto") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def bump(path: Path, seconds: int = 10) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + seconds * 10**9))


def docs(conn) -> dict[str, dict]:
    return {r["path"]: dict(r) for r in conn.execute("SELECT * FROM docs WHERE kind = 'doc'")}


def found(conn, word: str) -> list[str]:
    hits, _ = search(conn, parse_query(word), kinds=frozenset({"doc"}), limit=50, offset=0)
    return [h.path for h in hits]


@pytest.fixture
def notas(tmp_path):
    root = tmp_path / "notas"
    write(root / "alpha.md", "# Alpha título\ncontenido de alpha")
    write(root / "beta.txt", "contenido de beta")
    make_pdf(root / "gamma.pdf", ["texto del pdf gamma"])
    make_docx(root / "delta.docx", ["texto del docx delta"])
    (root / "grande.txt").write_bytes(b"x" * (3 * 1024 * 1024))
    (root / "roto.pdf").write_bytes(b"esto no es un pdf")
    return Folder("notas", root, ())


# --- run_night ----------------------------------------------------------------------------------------


def test_first_night_run(sconn, notas):
    result = indexer.run_night(sconn, make_config(notas, max_file_mb=1), Clock())
    rows = docs(sconn)
    status = {p: r["status"] for p, r in rows.items()}
    assert sorted(status.values()) == ["error", "ok", "ok", "ok", "ok", "too_large"]
    assert status["grande.txt"] == "too_large" and rows["grande.txt"]["sha256"] is None
    assert status["roto.pdf"] == "error" and rows["roto.pdf"]["error"]
    for stem in ("alpha", "beta", "gamma", "delta", "grande", "roto"):
        assert len(found(sconn, stem)) == 1, stem
    run = sconn.execute("SELECT * FROM index_runs").fetchall()
    assert len(run) == 1
    assert (run[0]["mode"], run[0]["outcome"]) == ("night", "ok")
    assert (run[0]["files_seen"], run[0]["files_indexed"], run[0]["errors"]) == (6, 6, 1)
    assert result["outcome"] == "ok"
    assert get_meta(sconn, "indexed_roots") == '["notas"]'
    assert rows["alpha.md"]["source_id"] == "notas/alpha.md" and rows["alpha.md"]["root"] == "notas"


def test_second_run_extracts_nothing(sconn, notas, spy):
    config = make_config(notas, max_file_mb=1)
    indexer.run_night(sconn, config, Clock())
    spy.clear()
    indexer.run_night(sconn, config, Clock())
    assert spy == []


def test_touched_edited_and_deleted(sconn, notas, spy):
    config = make_config(notas, max_file_mb=1)
    indexer.run_night(sconn, config, Clock())
    before = docs(sconn)["beta.txt"]
    spy.clear()
    bump(notas.path / "beta.txt")
    indexer.run_night(sconn, config, Clock())
    after = docs(sconn)["beta.txt"]
    assert spy == [] and after["mtime_ns"] != before["mtime_ns"] and after["sha256"] == before["sha256"]
    write(notas.path / "alpha.md", "# Nuevo\nzorro plateado")
    (notas.path / "gamma.pdf").unlink()
    indexer.run_night(sconn, config, Clock())
    assert spy == ["alpha.md"]
    assert found(sconn, "zorro") == ["alpha.md"]
    assert "gamma.pdf" not in docs(sconn)
    last = sconn.execute("SELECT * FROM index_runs ORDER BY id DESC LIMIT 1").fetchone()
    assert last["files_removed"] == 1


def test_unavailable_folder_keeps_rows_and_removed_folder_drops_them(tmp_path, sconn, notas):
    other = Folder("otra", write(tmp_path / "otra" / "o.md").parent, ())
    config = make_config(notas, other, max_file_mb=1)
    indexer.run_night(sconn, config, Clock())
    assert {r["root"] for r in sconn.execute("SELECT root FROM docs")} == {"notas", "otra"}
    os.rename(notas.path, tmp_path / "movida")
    indexer.run_night(sconn, config, Clock())
    assert len(docs(sconn)) == 7
    last = sconn.execute("SELECT * FROM index_runs ORDER BY id DESC LIMIT 1").fetchone()
    assert "notas" in last["detail"] and "unavailable" in last["detail"]
    indexer.run_night(sconn, make_config(other), Clock())
    assert set(docs(sconn)) == {"o.md"}
    assert get_meta(sconn, "indexed_roots") == '["otra"]'


def test_walk_incomplete_subtree_is_not_purged(sconn, tmp_path, monkeypatch):
    root = tmp_path / "n"
    write(root / "ok.md")
    write(root / "sub" / "x.md")
    folder = Folder("n", root, ())
    indexer.run_night(sconn, make_config(folder), Clock())
    real = os.scandir

    def scandir(path="."):
        if os.path.basename(str(path)) == "sub":
            raise PermissionError(errno.EACCES, "denied", str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    (root / "ok.md").unlink()
    indexer.run_night(sconn, make_config(folder), Clock())
    assert set(docs(sconn)) == {"sub/x.md"}


def test_memory_error_is_recorded_and_run_continues(sconn, notas, monkeypatch):
    real = indexer.extract

    def boom(path, kind, limits):
        if Path(path).name == "beta.txt":
            raise MemoryError
        return real(path, kind, limits)

    monkeypatch.setattr(indexer, "extract", boom)
    indexer.run_night(sconn, make_config(notas, max_file_mb=1), Clock())
    rows = docs(sconn)
    assert (rows["beta.txt"]["status"], rows["beta.txt"]["error"]) == ("error", "out of memory")
    assert rows["alpha.md"]["status"] == "ok" and rows["gamma.pdf"]["status"] == "ok"
    assert get_meta(sconn, "in_progress") is None


def test_empty_text_is_name_only(sconn, tmp_path):
    folder = Folder("n", write(tmp_path / "n" / "vacio.txt", "").parent, ())
    indexer.run_night(sconn, make_config(folder), Clock())
    assert docs(sconn)["vacio.txt"]["status"] == "name_only"
    assert found(sconn, "vacio") == ["vacio.txt"]


def test_killed_while_indexing_marker(sconn, tmp_path, spy):
    root = tmp_path / "notas"
    write(root / "a.md", "uno")
    make_pdf(root / "b.pdf", ["bomba"])
    write(root / "c.txt", "tres")
    folder = Folder("notas", root, ())
    config = make_config(folder)
    set_meta(sconn, "in_progress", "notas/b.pdf")
    indexer.run_night(sconn, config, Clock())
    row = docs(sconn)["b.pdf"]
    assert (row["status"], row["error"]) == ("error", "killed while indexing")
    assert get_meta(sconn, "in_progress") is None
    assert "b.pdf" not in spy and sorted(spy) == ["a.md", "c.txt"]
    assert found(sconn, "pdf") == ["b.pdf"]
    spy.clear()
    indexer.run_night(sconn, config, Clock())
    assert spy == []
    make_pdf(root / "b.pdf", ["otra cosa distinta"])
    bump(root / "b.pdf")
    indexer.run_night(sconn, config, Clock())
    assert spy == ["b.pdf"] and docs(sconn)["b.pdf"]["status"] == "ok"


def test_killed_marker_survives_a_full_run(sconn, tmp_path, spy):
    root = tmp_path / "notas"
    write(root / "a.md", "uno")
    make_pdf(root / "b.pdf", ["bomba"])
    write(root / "c.txt", "tres")
    config = make_config(Folder("notas", root, ()))
    set_meta(sconn, "in_progress", "notas/b.pdf")
    indexer.run_night(sconn, config, Clock())
    spy.clear()
    set_meta(sconn, "full_reindex", "1")
    result = indexer.run_night(sconn, config, Clock(), full=True)
    assert sorted(spy) == ["a.md", "c.txt"]
    assert result["outcome"] == "ok" and get_meta(sconn, "full_reindex") is None
    last = sconn.execute("SELECT * FROM index_runs ORDER BY id DESC LIMIT 1").fetchone()
    assert last["mode"] == "full"
    assert docs(sconn)["b.pdf"]["error"] == "killed while indexing"
    spy.clear()
    bump(root / "b.pdf")
    indexer.run_night(sconn, config, Clock(), full=True)
    assert sorted(spy) == ["a.md", "b.pdf", "c.txt"]


def test_meta_full_reindex_flag_forces_reextraction(sconn, notas, spy):
    config = make_config(notas, max_file_mb=1)
    indexer.run_night(sconn, config, Clock())
    spy.clear()
    set_meta(sconn, "full_reindex", "1")
    indexer.run_night(sconn, config, Clock())
    assert len(spy) == 5 and get_meta(sconn, "full_reindex") is None


def test_extraction_holds_no_write_lock(sconn, tmp_path):
    root = tmp_path / "n"
    write(root / "a.md", "uno")
    config = make_config(Folder("n", root, ()))
    started, release = threading.Event(), threading.Event()
    real = indexer.extract

    def slow(path, kind, limits):
        started.set()
        assert release.wait(30)
        return real(path, kind, limits)

    other = db.connect(tmp_path / "search.db")
    errors: list[BaseException] = []

    def work():
        try:
            indexer.run_night(sconn, config, Clock())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    orig = indexer.extract
    indexer.extract = slow
    thread = threading.Thread(target=work)
    try:
        thread.start()
        assert started.wait(10)
        # busy_timeout is 5 s: if the indexer held the write lock this would raise "database is locked"
        with db.transaction(other):
            set_meta(other, "probe", "1")
    finally:
        indexer.extract = orig
        release.set()
        thread.join(30)
        other.close()
    assert errors == [] and get_meta(sconn, "probe") == "1"
    assert docs(sconn)["a.md"]["status"] == "ok"


def test_permission_error_on_open(sconn, tmp_path, monkeypatch):
    root = tmp_path / "n"
    write(root / "secreto.txt", "contenido")
    write(root / "otro.txt", "contenido")
    real_open = Path.open

    def fake_open(self, *args, **kwargs):
        if self.name == "secreto.txt":
            raise PermissionError(errno.EACCES, "denied")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fake_open)
    indexer.run_night(sconn, make_config(Folder("n", root, ())), Clock())
    row = docs(sconn)["secreto.txt"]
    assert (row["status"], row["error"]) == ("error", "EACCES")
    assert found(sconn, "secreto") == ["secreto.txt"]
    assert docs(sconn)["otro.txt"]["status"] == "ok"


def test_stop_request_ends_the_run_interrupted(sconn, notas, spy):
    flags = iter([False, False, True])
    result = indexer.run_night(
        sconn, make_config(notas, max_file_mb=1), Clock(), should_stop=lambda: next(flags, True)
    )
    assert result["outcome"] == "interrupted" and len(spy) == 1
    last = sconn.execute("SELECT outcome, finished_at FROM index_runs").fetchone()
    assert last["outcome"] == "interrupted" and last["finished_at"]
    assert get_meta(sconn, "indexed_roots") is None


def test_extract_error_is_indexed_by_name(sconn, tmp_path, monkeypatch):
    root = tmp_path / "n"
    write(root / "mal.txt", "x")

    def bad(path, kind, limits):
        raise ExtractError("corrupt")

    monkeypatch.setattr(indexer, "extract", bad)
    result = indexer.run_night(sconn, make_config(Folder("n", root, ())), Clock())
    assert docs(sconn)["mal.txt"]["error"] == "corrupt" and result["errors"] == 1


def test_index_file_outcomes(sconn, tmp_path):
    root = tmp_path / "n"
    path = write(root / "a.md", "uno")
    folder = Folder("n", root, ())
    exts = frozenset(DEFAULT_EXTENSIONS)
    limits = Limits()
    now = Clock()()
    entry = scanner.entry_for(folder, path, exts)
    assert indexer.index_file(sconn, folder, entry, None, limits, now) == "indexed"
    state = db_state = sconn.execute("SELECT mtime_ns, size, sha256 FROM docs").fetchone()
    known = (state[0], state[1], state[2])
    assert indexer.index_file(sconn, folder, entry, known, limits, now) == "unchanged"
    bump(path)
    entry = scanner.entry_for(folder, path, exts)
    assert indexer.index_file(sconn, folder, entry, known, limits, now) == "touched"
    path.unlink()
    assert indexer.index_file(sconn, folder, entry, known, limits, now) == "removed"
    assert docs(sconn) == {} and db_state is not None
    assert indexer.index_file(sconn, folder, entry, None, limits, now) == "unchanged"


def test_doc_meta_has_folder_name_and_spaced_path(sconn, tmp_path):
    root = tmp_path / "trabajo_x"
    write(root / "sub_dir" / "informe-final.v2.md", "contenido")
    indexer.run_night(sconn, make_config(Folder("trabajo_x", root, ())), Clock())
    meta = sconn.execute("SELECT meta FROM docs_fts").fetchone()[0]
    assert meta == "trabajo x sub dir informe final v2 md"
    assert found(sconn, "trabajo") == ["sub_dir/informe-final.v2.md"]


def test_doc_meta_has_no_control_chars(tmp_path):
    root = tmp_path / "n"
    path = write(root / "a.md", "x")
    folder = Folder("n", root, ())
    entry = scanner.entry_for(folder, path, frozenset(DEFAULT_EXTENSIONS))
    entry = scanner.ScanEntry(entry.source_id, "a\x02b.md", entry.abspath, "md", entry.mtime_ns, entry.size)
    row, _ = indexer._doc_row(folder, entry, title="t", content="c", status="ok", sha256="h")
    assert "\x02" not in row.meta


def test_absurd_mtime_gives_no_modified_at(tmp_path):
    root = tmp_path / "n"
    path = write(root / "a.md", "x")
    folder = Folder("n", root, ())
    entry = scanner.entry_for(folder, path, frozenset(DEFAULT_EXTENSIONS))
    entry = scanner.ScanEntry(entry.source_id, entry.rel, entry.abspath, "md", 10**30, entry.size)
    row, _ = indexer._doc_row(folder, entry, title="t", content="c", status="ok", sha256="h")
    assert row.modified_at is None


def test_touched_file_updates_modified_at(sconn, tmp_path):
    root = tmp_path / "n"
    path = write(root / "a.md", "uno")
    config = make_config(Folder("n", root, ()))
    indexer.run_night(sconn, config, Clock())
    before = docs(sconn)["a.md"]["modified_at"]
    bump(path, 3600)
    indexer.run_night(sconn, config, Clock())
    after = docs(sconn)["a.md"]["modified_at"]
    assert after != before and after > before


def _slow_extract(path, kind, limits):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        time.sleep(0.01)
    raise AssertionError("the deadline never fired")


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="needs signal.setitimer (Linux)")
def test_per_file_timeout_marks_the_file_as_error(sconn, tmp_path, monkeypatch):
    root = tmp_path / "n"
    write(root / "a.md", "uno")
    write(root / "b.md", "dos")
    monkeypatch.setattr(indexer, "FILE_TIMEOUT_S", 0.2)
    monkeypatch.setattr(indexer, "_deadline_enabled", True)
    calls = []

    def slow_then_fast(path, kind, limits):
        calls.append(path.name)
        if path.name == "a.md":
            return _slow_extract(path, kind, limits)
        return real(path, kind, limits)

    real = indexer.extract
    monkeypatch.setattr(indexer, "extract", slow_then_fast)
    previous = signal.getsignal(signal.SIGALRM)
    result = indexer.run_night(sconn, make_config(Folder("n", root, ())), Clock())
    assert docs(sconn)["a.md"]["status"] == "error" and docs(sconn)["a.md"]["error"] == "timeout"
    assert docs(sconn)["b.md"]["status"] == "ok"
    assert result["errors"] == 1 and calls == ["a.md", "b.md"]
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)
    assert signal.getsignal(signal.SIGALRM) == previous
    assert get_meta(sconn, "in_progress") is None


def test_deadline_is_disarmed_by_default(sconn, tmp_path, monkeypatch):
    armed = []
    monkeypatch.setattr(signal, "setitimer", lambda *a: armed.append(a), raising=False)
    root = tmp_path / "n"
    write(root / "a.md", "uno")
    indexer.run_night(sconn, make_config(Folder("n", root, ())), Clock())
    assert armed == []
    assert issubclass(ExtractTimeout, TimeoutError)
    with indexer._file_deadline():  # a no-op context, also on Windows
        pass


# --- run_queue ----------------------------------------------------------------------------------------


def enqueue(conn, folder: Folder, rel: str, queued_at: str = "2026-12-09T06:00:00Z") -> None:
    with db.transaction(conn):
        conn.execute(
            "INSERT OR REPLACE INTO queue (source_id, root, path, queued_at) VALUES (?, ?, ?, ?)",
            (f"{folder.name}/{rel}", folder.name, rel, queued_at),
        )


def queue_ids(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT source_id FROM queue ORDER BY source_id")]


def test_queue_reindexes_small_drops_large_and_deleted(sconn, tmp_path):
    root = tmp_path / "n"
    write(root / "peque.md", "version uno")
    folder = Folder("n", root, ())
    config = make_config(folder, max_file_mb=5, live_max_mb=1)
    indexer.run_night(sconn, config, Clock())
    write(root / "peque.md", "version dos jirafa")
    bump(root / "peque.md")
    (root / "enorme.txt").write_bytes(b"x" * (2 * 1024 * 1024))
    write(root / "borrar.md", "adios")
    indexer.run_night(sconn, config, Clock())
    (root / "borrar.md").unlink()
    for rel in ("peque.md", "enorme.txt", "borrar.md", "nunca.md"):
        enqueue(sconn, folder, rel)
    write(root / "peque.md", "version tres okapi")
    bump(root / "peque.md", 20)
    result = indexer.run_queue(sconn, config, Clock())
    assert queue_ids(sconn) == []
    assert found(sconn, "okapi") == ["peque.md"]
    assert "borrar.md" not in docs(sconn)
    assert result["outcome"] == "ok"
    assert sconn.execute("SELECT mode FROM index_runs ORDER BY id DESC LIMIT 1").fetchone()[0] == "queue"


def test_queue_large_file_is_not_indexed(sconn, tmp_path):
    root = tmp_path / "n"
    (root).mkdir()
    (root / "enorme.txt").write_bytes(b"leopardo " * 300_000)
    folder = Folder("n", root, ())
    enqueue(sconn, folder, "enorme.txt")
    indexer.run_queue(sconn, make_config(folder, max_file_mb=5, live_max_mb=1), Clock())
    assert queue_ids(sconn) == [] and docs(sconn) == {}


def test_queue_unknown_folder_dropped_unavailable_folder_kept(sconn, tmp_path):
    root = tmp_path / "n"
    write(root / "a.md")
    folder = Folder("n", root, ())
    ghost = Folder("fantasma", tmp_path / "fantasma", ())
    gone = Folder("ausente", tmp_path / "ausente", ())
    for f in (ghost, gone):
        enqueue(sconn, f, "x.md")
    indexer.run_queue(sconn, make_config(folder, gone), Clock())
    assert queue_ids(sconn) == ["ausente/x.md"]


def test_queue_never_indexes_links_out_of_the_root_hidden_or_ignored(sconn, tmp_path):
    root = tmp_path / "notas"
    write(root / "ok.md", "normal")
    write(root / ".oculto.md", "ornitorrinco oculto")
    write(root / "priv" / "s.md", "ornitorrinco ignorado")
    secret = write(tmp_path / "fuera" / "email-accounts.yml", "ornitorrinco secreto")
    secret_txt = secret.with_suffix(".txt")
    secret.rename(secret_txt)
    linked = False
    try:
        os.symlink(secret_txt, root / "x.txt")
        linked = True
    except (OSError, NotImplementedError):
        pass
    folder = Folder("notas", root, ("priv/*",))
    config = make_config(folder)
    # a poisoned doc row that should be removed as well
    rels = [".oculto.md", "priv/s.md", *(["x.txt"] if linked else [])]
    for rel in rels:
        enqueue(sconn, folder, rel)
    indexer.run_queue(sconn, config, Clock())
    assert queue_ids(sconn) == []
    assert found(sconn, "ornitorrinco") == []
    assert docs(sconn) == {}
    if not linked:
        pytest.skip("symlinks unavailable: hidden and ignored paths checked only")


def test_queue_lost_update(sconn, tmp_path, monkeypatch):
    root = tmp_path / "n"
    write(root / "a.md", "uno")
    folder = Folder("n", root, ())
    enqueue(sconn, folder, "a.md")
    real = indexer.extract

    def racing(path, kind, limits):
        enqueue(sconn, folder, "a.md", "2026-12-09T06:30:00Z")  # the watcher queues it again
        return real(path, kind, limits)

    monkeypatch.setattr(indexer, "extract", racing)
    indexer.run_queue(sconn, make_config(folder), Clock())
    row = sconn.execute("SELECT queued_at FROM queue").fetchone()
    assert row["queued_at"] == "2026-12-09T06:30:00Z"
    assert docs(sconn)["a.md"]["status"] == "ok"


def test_night_run_deletes_covered_queue_rows(sconn, tmp_path):
    root = tmp_path / "n"
    write(root / "a.md")
    folder = Folder("n", root, ())
    enqueue(sconn, folder, "a.md", iso_utc(T0))
    enqueue(sconn, folder, "b.md", "2099-01-01T00:00:00Z")
    indexer.run_night(sconn, make_config(folder), Clock())
    assert queue_ids(sconn) == ["n/b.md"]


# --- main / subprocess --------------------------------------------------------------------------------


def write_config(tmp_path: Path, root: Path) -> Path:
    cfg = tmp_path / "search.yml"
    cfg.write_text(f'folders:\n  - name: notas\n    path: "{root.as_posix()}"\n', encoding="utf-8")
    return cfg


def sha_of(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_main_refuses_a_changed_config(tmp_path):
    root = tmp_path / "notas"
    write(root / "a.md")
    cfg = write_config(tmp_path, root)
    dbp = tmp_path / "idx.db"
    code = indexer.main(["night", "--config", str(cfg), "--db", str(dbp), "--config-sha256", "0" * 64])
    assert code == 3 and not dbp.exists()


def test_main_runs_in_process(tmp_path):
    root = tmp_path / "notas"
    write(root / "a.md", "hola")
    cfg = write_config(tmp_path, root)
    dbp = tmp_path / "idx.db"
    argv = ["--config", str(cfg), "--db", str(dbp), "--config-sha256", sha_of(cfg)]
    assert indexer.main(["night", *argv]) == 0
    conn = db.connect(dbp)
    assert list(docs(conn)) == ["a.md"]
    write(root / "b.md", "otra")
    enqueue(conn, Folder("notas", root, ()), "b.md")
    conn.close()
    assert indexer.main(["queue", *argv]) == 0
    assert indexer.main(["full", *argv]) == 0
    conn = db.connect(dbp)
    assert sorted(docs(conn)) == ["a.md", "b.md"]
    assert [r[0] for r in conn.execute("SELECT mode FROM index_runs ORDER BY id")] == [
        "night",
        "queue",
        "full",
    ]
    conn.close()


def test_main_exit_codes(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        indexer.main(["bogus"])
    assert exc.value.code == 2
    cfg = tmp_path / "search.yml"
    cfg.write_text("folders: nope\n", encoding="utf-8")
    argv = ["night", "--config", str(cfg), "--db", str(tmp_path / "x.db"), "--config-sha256", "0"]
    assert indexer.main(argv) == 1
    cfg.write_text("# disabled\n", encoding="utf-8")
    assert indexer.main(argv) == 0


def _child_cmd(*args: str) -> list[str]:
    if sys.platform == "win32":
        # temp paths on Windows are not POSIX paths: relax the path character rule in the child only
        code = (
            "import runpy, sys; from app.search import config; config._well_formed = lambda p: True; "
            "sys.argv[0] = 'app.search.indexer'; runpy.run_module('app.search.indexer', run_name='__main__')"
        )
        return [sys.executable, "-c", code, *args]
    return [sys.executable, "-m", "app.search.indexer", *args]


def _run_child(args, env_extra=None):
    env = {**os.environ, **(env_extra or {})}
    return subprocess.run(
        _child_cmd(*args), cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120, check=False
    )


def test_subprocess_night_run(tmp_path):
    root = tmp_path / "notas"
    write(root / "a.md", "hola")
    write(root / "b.txt", "adios")
    cfg = write_config(tmp_path, root)
    dbp = tmp_path / "idx.db"
    proc = _run_child(["night", "--config", str(cfg), "--db", str(dbp), "--config-sha256", sha_of(cfg)])
    assert proc.returncode == 0, proc.stderr
    conn = db.connect(dbp)
    assert sorted(docs(conn)) == ["a.md", "b.txt"]
    conn.close()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="RLIMIT_AS and oom_score_adj are Linux only")
def test_subprocess_selftest_limits(tmp_path):
    root = tmp_path / "notas"
    write(root / "a.md")
    cfg = write_config(tmp_path, root)
    proc = _run_child(
        ["night", "--config", str(cfg), "--db", str(tmp_path / "i.db"), "--config-sha256", sha_of(cfg)],
        {"ASSISTANT_SEARCH_INDEXER_SELFTEST": "1"},
    )
    assert proc.returncode == 0, proc.stderr
    assert f"rlimit_as={256 * 2**20}" in proc.stderr
    assert "oom_score_adj=1000" in proc.stderr
    assert "nice=19" in proc.stderr
