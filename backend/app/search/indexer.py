"""Indexer program (specs/local-search/prd3.md section 2): ``python -m app.search.indexer night|queue|full``.

Runs as a separate, niced, address-space-limited process launched by ``SearchService``. One file at a time;
all file I/O happens outside any transaction, only the final write of each file is a short transaction.
``run_night`` / ``run_queue`` are plain functions (tests call them in-process with a fake ``now_fn``).
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import errno
import gc
import hashlib
import json
import logging
import os
import re
import signal
import sqlite3
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

from app import db
from app.db import SchemaTooNewError
from app.search import scanner
from app.search.config import Folder, Limits, SearchConfig, SearchConfigError, load_search_config
from app.search.extract import ExtractError, ExtractTimeout, extract, strip_control
from app.search.scanner import ScanEntry, needs_update, root_available
from app.search.store import (
    DocRow,
    delete_doc,
    doc_state,
    finish_run,
    get_meta,
    open_search_db,
    set_meta,
    start_run,
    touch_doc,
    upsert_doc,
)
from app.timeutil import iso_utc, utcnow

log = logging.getLogger("app.search.indexer")

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_CONFIG_CHANGED = 0, 1, 2, 3
KILLED = "killed while indexing"
PURGE_BATCH = 500
_CHUNK = 1024 * 1024
FILE_TIMEOUT_S = 120.0  # wall-clock bound of one extraction (Linux, indexer subprocess only)
_META_SEPARATORS = re.compile(r"[/_.-]")
_deadline_enabled = False  # armed by main() only: never in the service process or in tests

Known = tuple[int, int, str | None]


def _never() -> bool:
    return False


# --- one file -----------------------------------------------------------------------------------------


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _errno_name(exc: OSError) -> str:
    return errno.errorcode.get(exc.errno or 0, type(exc).__name__)


def _on_alarm(signum, frame) -> None:
    raise ExtractTimeout("timeout")


@contextlib.contextmanager
def _file_deadline() -> Iterator[None]:
    """Bound the wrapped call to ``FILE_TIMEOUT_S`` with SIGALRM. A no-op unless ``main()`` armed it, where
    ``signal.setitimer`` is missing (Windows) and off the main thread."""
    if (
        not _deadline_enabled
        or not hasattr(signal, "setitimer")
        or threading.current_thread() is not threading.main_thread()
    ):
        yield
        return
    previous = signal.signal(signal.SIGALRM, _on_alarm)
    signal.setitimer(signal.ITIMER_REAL, FILE_TIMEOUT_S)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _modified_at(entry: ScanEntry) -> str | None:
    try:
        return iso_utc(dt.datetime.fromtimestamp(entry.mtime_ns // 10**9, dt.UTC))
    except (ValueError, OverflowError, OSError):
        return None


def _doc_meta(folder: Folder, entry: ScanEntry) -> str:
    return " ".join(strip_control(_META_SEPARATORS.sub(" ", f"{folder.name} {entry.rel}")).split())


def _doc_row(
    folder: Folder,
    entry: ScanEntry,
    *,
    title: str,
    content: str,
    status: str,
    sha256: str | None,
    truncated: bool = False,
    error: str | None = None,
) -> tuple[DocRow, str]:
    row = DocRow(
        kind="doc",
        source_id=entry.source_id,
        title=title,
        content=content,
        meta=_doc_meta(folder, entry),
        modified_at=_modified_at(entry),
        meta_json={
            "folder": folder.name,
            "path": entry.rel,
            "size": entry.size,
            "status": status,
            "truncated": truncated,
        },
        root=folder.name,
        path=entry.rel,
        # always the values seen BEFORE reading: a file that changes while read is picked up next run
        mtime_ns=entry.mtime_ns,
        size=entry.size,
        sha256=sha256,
        status=status,
        truncated=truncated,
        error=error,
    )
    return row, "error" if status == "error" else "indexed"


def _drop_queue_row(conn: sqlite3.Connection, queue_key: tuple[str, str] | None) -> None:
    if queue_key is not None:
        conn.execute("DELETE FROM queue WHERE source_id = ? AND queued_at = ?", queue_key)


def index_file(
    conn: sqlite3.Connection,
    folder: Folder,
    entry: ScanEntry,
    known: Known | None,
    limits: Limits,
    now: dt.datetime,
    *,
    queue_key: tuple[str, str] | None = None,
) -> str:
    """Index one file. Returns ``unchanged``, ``touched``, ``indexed``, ``error`` or ``removed`` (the file
    vanished and its row was deleted). ``queue_key`` = (source_id, queued_at) of the queue row to delete,
    conditionally, in the same transaction as the index write."""
    if not needs_update(entry, known):
        if queue_key is not None:
            with db.transaction(conn):
                _drop_queue_row(conn, queue_key)
        return "unchanged"
    name = entry.abspath.name
    marked = False
    outcome: str
    row: DocRow | None = None
    try:
        if entry.size > limits.max_file_mb * 1024 * 1024:
            row, outcome = _doc_row(folder, entry, title=name, content="", status="too_large", sha256=None)
        else:
            sha = _hash_file(entry.abspath)
            if known is not None and known[2] == sha:
                outcome = "touched"
            else:
                with db.transaction(conn):  # poison-file marker, committed before the risky part
                    set_meta(conn, "in_progress", entry.source_id)
                marked = True
                try:
                    with _file_deadline():
                        done = extract(entry.abspath, entry.kind, limits)
                except ExtractTimeout:
                    row, outcome = _doc_row(
                        folder, entry, title=name, content="", status="error", sha256=None, error="timeout"
                    )
                except ExtractError as exc:
                    row, outcome = _doc_row(
                        folder,
                        entry,
                        title=name,
                        content="",
                        status="error",
                        sha256=sha,
                        error=str(exc)[:200],
                    )
                except MemoryError:
                    gc.collect()
                    row, outcome = _doc_row(
                        folder,
                        entry,
                        title=name,
                        content="",
                        status="error",
                        sha256=None,
                        error="out of memory",
                    )
                else:
                    if done.text.strip():
                        row, outcome = _doc_row(
                            folder,
                            entry,
                            title=done.title,
                            content=done.text,
                            status="ok",
                            sha256=sha,
                            truncated=done.truncated,
                        )
                    else:
                        row, outcome = _doc_row(
                            folder, entry, title=name, content="", status="name_only", sha256=sha
                        )
    except FileNotFoundError:
        outcome = "removed"
    except OSError as exc:
        row, outcome = _doc_row(
            folder, entry, title=name, content="", status="error", sha256=None, error=_errno_name(exc)
        )
    with db.transaction(conn):
        if outcome == "removed":
            if not delete_doc(conn, "doc", entry.source_id):
                outcome = "unchanged"
        elif outcome == "touched":
            touch_doc(
                conn,
                "doc",
                entry.source_id,
                mtime_ns=entry.mtime_ns,
                size=entry.size,
                modified_at=_modified_at(entry),
            )
        else:
            assert row is not None
            upsert_doc(conn, row, now)
        if marked:
            set_meta(conn, "in_progress", None)
        _drop_queue_row(conn, queue_key)
    return outcome


# --- shared run helpers -------------------------------------------------------------------------------


def _recover_in_progress(conn: sqlite3.Connection, config: SearchConfig, now: dt.datetime) -> None:
    """A leftover ``in_progress`` marker means the previous run was killed while extracting that file."""
    marker = get_meta(conn, "in_progress")
    if not marker:
        return
    name, _, rel = marker.partition("/")
    folder = config.folder(name)
    log.warning("search indexer: previous run was killed while indexing %s", marker)
    if folder is None or not rel or not root_available(folder):
        with db.transaction(conn):  # nothing safe to record; the folder's rows are handled elsewhere
            set_meta(conn, "in_progress", None)
        return
    entry = scanner.entry_for(folder, folder.path / rel, config.extensions)
    with db.transaction(conn):
        if entry is None:
            delete_doc(conn, "doc", marker)
        else:
            row, _ = _doc_row(
                folder, entry, title=entry.abspath.name, content="", status="error", sha256=None, error=KILLED
            )
            upsert_doc(conn, row, now)
        set_meta(conn, "in_progress", None)


def _tally(counts: dict, outcome: str) -> None:
    if outcome in ("indexed", "error"):
        counts["files_indexed"] += 1
    if outcome == "error":
        counts["errors"] += 1
    if outcome == "removed":
        counts["files_removed"] += 1


def _delete_rows(conn: sqlite3.Connection, source_ids: list[str]) -> int:
    removed = 0
    for i in range(0, len(source_ids), PURGE_BATCH):
        with db.transaction(conn):
            removed += sum(delete_doc(conn, "doc", sid) for sid in source_ids[i : i + PURGE_BATCH])
    return removed


def _under(rel: str, prefixes: list[str]) -> bool:
    return any(p == "" or rel == p or rel.startswith(p + "/") for p in prefixes)


def _result(run_id: int, outcome: str, counts: dict) -> dict:
    return {"run_id": run_id, "outcome": outcome, **counts}


# --- night ----------------------------------------------------------------------------------------------


def run_night(
    conn: sqlite3.Connection,
    config: SearchConfig,
    now_fn: Callable[[], dt.datetime],
    *,
    full: bool = False,
    should_stop: Callable[[], bool] = _never,
) -> dict:
    mode = "full" if full else "night"
    started = now_fn()
    run_id = start_run(conn, mode, started)
    counts = {"files_seen": 0, "files_indexed": 0, "files_removed": 0, "errors": 0}
    unavailable: list[str] = []
    try:
        outcome = _night(conn, config, now_fn, started, full, should_stop, counts, unavailable)
    except Exception:
        finish_run(conn, run_id, now_fn(), "failed", **counts)
        raise
    detail = "; ".join(f"folder {name} unavailable" for name in unavailable) or None
    finish_run(conn, run_id, now_fn(), outcome, **counts, detail=detail)
    return _result(run_id, outcome, counts) | {"detail": detail}


def _night(conn, config, now_fn, started, full, should_stop, counts, unavailable) -> str:
    _recover_in_progress(conn, config, started)
    full = full or get_meta(conn, "full_reindex") == "1"
    names = [f.name for f in config.folders]
    removed = [
        r[0]
        for r in conn.execute(
            f"SELECT source_id FROM docs WHERE kind = 'doc' AND root NOT IN ({db.placeholders(len(names))})",
            names,
        ).fetchall()
    ]
    counts["files_removed"] += _delete_rows(conn, removed)
    scanned: list[str] = []
    for folder in config.folders:
        if should_stop():
            return "interrupted"
        if not root_available(folder):
            log.warning("search folder %s unavailable, index kept", folder.name)
            unavailable.append(folder.name)
            continue
        state = doc_state(conn, folder.name)
        killed = {
            r[0]
            for r in conn.execute(
                "SELECT source_id FROM docs WHERE kind = 'doc' AND root = ? AND error = ?",
                (folder.name, KILLED),
            ).fetchall()
        }
        incomplete: list[str] = []
        seen: set[str] = set()
        for entry in scanner.walk_root(folder, config.extensions, incomplete):
            if should_stop():
                return "interrupted"
            seen.add(entry.source_id)
            counts["files_seen"] += 1
            known = state.get(entry.source_id)
            if full and entry.source_id not in killed:
                known = None
            _tally(counts, index_file(conn, folder, entry, known, config.limits, now_fn()))
        prefix = len(folder.name) + 1
        stale = [sid for sid in state if sid not in seen and not _under(sid[prefix:], incomplete)]
        counts["files_removed"] += _delete_rows(conn, stale)
        scanned.append(folder.name)
        with db.transaction(conn):
            try:
                roots = [str(r) for r in json.loads(get_meta(conn, "indexed_roots") or "[]")]
            except ValueError:
                roots = []
            roots = [r for r in names if r in roots or r == folder.name]
            set_meta(conn, "indexed_roots", json.dumps(roots))
    with db.transaction(conn):
        # the scan covered the queue rows of the folders it scanned (an unavailable folder keeps its rows)
        if scanned:
            conn.execute(
                f"DELETE FROM queue WHERE queued_at <= ? AND root IN ({db.placeholders(len(scanned))})",
                (iso_utc(started), *scanned),
            )
        set_meta(conn, "full_reindex", None)
    return "ok"


# --- queue ----------------------------------------------------------------------------------------------


def run_queue(
    conn: sqlite3.Connection,
    config: SearchConfig,
    now_fn: Callable[[], dt.datetime],
    *,
    should_stop: Callable[[], bool] = _never,
) -> dict:
    started = now_fn()
    run_id = start_run(conn, "queue", started)
    counts = {"files_seen": 0, "files_indexed": 0, "files_removed": 0, "errors": 0}
    try:
        outcome = _queue(conn, config, now_fn, started, should_stop, counts)
    except Exception:
        finish_run(conn, run_id, now_fn(), "failed", **counts)
        raise
    finish_run(conn, run_id, now_fn(), outcome, **counts)
    return _result(run_id, outcome, counts)


def _queue(conn, config, now_fn, started, should_stop, counts) -> str:
    _recover_in_progress(conn, config, started)
    rows = conn.execute(
        "SELECT source_id, root, path, queued_at FROM queue ORDER BY queued_at, source_id"
    ).fetchall()
    available: dict[str, bool] = {}
    live_max = config.limits.live_max_mb * 1024 * 1024
    for row in rows:
        if should_stop():
            return "interrupted"
        counts["files_seen"] += 1
        key = (row["source_id"], row["queued_at"])
        folder = config.folder(row["root"])
        if folder is None:
            _drop(conn, key, None)
            continue
        if folder.name not in available:
            available[folder.name] = root_available(folder)
        if not available[folder.name]:
            continue
        abspath = folder.path / row["path"]
        if not os.path.lexists(abspath):
            counts["files_removed"] += _drop(conn, key, row["source_id"])
            continue
        entry = scanner.entry_for(folder, abspath, config.extensions)
        if entry is None:
            counts["files_removed"] += _drop(conn, key, row["source_id"])
            continue
        if entry.size > live_max:
            _drop(conn, key, None)  # the night run takes it
            continue
        known = doc_state_one(conn, entry.source_id)
        _tally(counts, index_file(conn, folder, entry, known, config.limits, now_fn(), queue_key=key))
    return "ok"


def doc_state_one(conn: sqlite3.Connection, source_id: str) -> Known | None:
    r = conn.execute(
        "SELECT mtime_ns, size, sha256 FROM docs WHERE kind = 'doc' AND source_id = ?", (source_id,)
    ).fetchone()
    return None if r is None else (r["mtime_ns"], r["size"], r["sha256"])


def _drop(conn: sqlite3.Connection, key: tuple[str, str], delete_source_id: str | None) -> int:
    """Drop one queue row (conditionally) and, when asked, the indexed item. Returns rows deleted."""
    with db.transaction(conn):
        removed = delete_doc(conn, "doc", delete_source_id) if delete_source_id else False
        _drop_queue_row(conn, key)
    return 1 if removed else 0


# --- program ----------------------------------------------------------------------------------------------


def _process_setup(limits: Limits) -> dict[str, str]:
    """Linux-only: nice, address-space limit, OOM preference. Each step is skipped on failure."""
    report = {"rlimit_as": "n/a", "oom_score_adj": "n/a", "nice": "n/a"}
    if not sys.platform.startswith("linux"):
        log.debug("search indexer: process setup skipped on %s", sys.platform)
        return report
    try:
        report["nice"] = str(os.nice(19 - os.nice(0)))
    except OSError as exc:
        log.debug("search indexer: nice failed: %s", exc)
    try:
        import resource

        cap = limits.indexer_as_mb * 2**20
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
        report["rlimit_as"] = str(resource.getrlimit(resource.RLIMIT_AS)[0])
    except (OSError, ValueError, ImportError) as exc:
        log.debug("search indexer: RLIMIT_AS failed: %s", exc)
    try:
        with open("/proc/self/oom_score_adj", "w") as fh:
            fh.write("1000")
        with open("/proc/self/oom_score_adj") as fh:
            report["oom_score_adj"] = fh.read().strip()
    except OSError as exc:
        log.debug("search indexer: oom_score_adj failed: %s", exc)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.search.indexer")
    parser.add_argument("mode", choices=("night", "queue", "full"))
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--config-sha256", required=True)
    args = parser.parse_args(argv)  # exits 2 on a usage error
    logging.basicConfig(level=logging.INFO)
    try:
        config = load_search_config(args.config, explicit=True)
    except SearchConfigError as exc:
        log.error("search config error: %s", exc)
        return EXIT_ERROR
    if config is None:
        log.info("search documents disabled, nothing to index")
        return EXIT_OK
    if config.source_sha256 != args.config_sha256:
        log.error("search.yml changed since the service started; restart the service")
        return EXIT_CONFIG_CHANGED
    report = _process_setup(config.limits)
    global _deadline_enabled
    _deadline_enabled = hasattr(signal, "setitimer")
    if os.environ.get("ASSISTANT_SEARCH_INDEXER_SELFTEST") == "1":
        print(" ".join(f"{k}={v}" for k, v in report.items()), file=sys.stderr, flush=True)
        return EXIT_OK
    try:
        conn = open_search_db(args.db)
    except (SchemaTooNewError, sqlite3.Error, OSError) as exc:
        log.error("search indexer cannot open %s: %s: %s", args.db.name, type(exc).__name__, exc)
        return EXIT_ERROR
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        if args.mode == "queue":
            result = run_queue(conn, config, utcnow, should_stop=stop.is_set)
        else:
            result = run_night(conn, config, utcnow, full=args.mode == "full", should_stop=stop.is_set)
    except sqlite3.Error as exc:
        log.error("search indexer %s failed: %s: %s", args.mode, type(exc).__name__, exc)
        return EXIT_ERROR
    finally:
        conn.close()
    log.info(
        "search indexer %s %s: seen=%d indexed=%d removed=%d errors=%d",
        args.mode,
        result["outcome"],
        result["files_seen"],
        result["files_indexed"],
        result["files_removed"],
        result["errors"],
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
