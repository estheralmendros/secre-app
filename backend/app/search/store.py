"""search.db access: open/migrate, docs + docs_fts upserts, ranked two-phase search, status reads
(specs/local-search/prd2.md section 3).

All functions take a connection from ``db.connect`` and never hold a cursor past the call. Writes that
form one unit are wrapped by the caller in ``db.transaction``.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import html
import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from app import db
from app.search import SEARCH_MIGRATIONS_DIR
from app.search.query import ParsedQuery, QueryError
from app.timeutil import iso_utc

__all__ = ["SEARCH_MIGRATIONS_DIR"]

MARK_START, MARK_END = "\x02", "\x03"
SNIPPET_TOKENS = 16
BM25_WEIGHTS = (10.0, 1.0, 2.0)  # title, content, meta
MAX_LIMIT = 50
MAX_OFFSET = 1000
KEEP_RUNS = 30
_RUN_COUNTS = ("files_seen", "files_indexed", "files_removed", "errors", "detail")


def fts5_available() -> bool:
    """CREATE VIRTUAL TABLE t USING fts5(x, tokenize='unicode61 remove_diacritics 2') in :memory:."""
    try:
        conn = sqlite3.connect(":memory:")
    except sqlite3.Error:
        return False
    try:
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(x, tokenize='unicode61 remove_diacritics 2')")
        return True
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def open_search_db(path: Path) -> sqlite3.Connection:
    db.check_schema_file(path, SEARCH_MIGRATIONS_DIR)
    conn = db.connect(path)
    try:
        db.migrate(conn, SEARCH_MIGRATIONS_DIR)
    except BaseException:
        conn.close()
        raise
    return conn


@dataclass(frozen=True)
class DocRow:
    kind: str
    source_id: str
    title: str
    content: str
    meta: str
    modified_at: str | None
    meta_json: dict = field(default_factory=dict)
    root: str | None = None
    path: str | None = None
    mtime_ns: int | None = None
    size: int | None = None
    sha256: str | None = None
    status: str = "ok"
    truncated: bool = False
    error: str | None = None


_UPSERT = """
INSERT INTO docs (kind, source_id, root, path, title, modified_at, mtime_ns, size, sha256, status,
                  truncated, error, meta_json, indexed_at)
VALUES (:kind, :source_id, :root, :path, :title, :modified_at, :mtime_ns, :size, :sha256, :status,
        :truncated, :error, :meta_json, :indexed_at)
ON CONFLICT(kind, source_id) DO UPDATE SET
  root = excluded.root, path = excluded.path, title = excluded.title,
  modified_at = excluded.modified_at, mtime_ns = excluded.mtime_ns, size = excluded.size,
  sha256 = excluded.sha256, status = excluded.status, truncated = excluded.truncated,
  error = excluded.error, meta_json = excluded.meta_json, indexed_at = excluded.indexed_at
RETURNING id
"""


def upsert_doc(conn: sqlite3.Connection, row: DocRow, now: dt.datetime) -> int:
    """Insert or update the ``docs`` row and replace its ``docs_fts`` row. Caller wraps in a transaction."""
    params = {
        "kind": row.kind,
        "source_id": row.source_id,
        "root": row.root,
        "path": row.path,
        "title": row.title,
        "modified_at": row.modified_at,
        "mtime_ns": row.mtime_ns,
        "size": row.size,
        "sha256": row.sha256,
        "status": row.status,
        "truncated": 1 if row.truncated else 0,
        "error": row.error,
        "meta_json": json.dumps(row.meta_json, ensure_ascii=False),
        "indexed_at": iso_utc(now),
    }
    doc_id = conn.execute(_UPSERT, params).fetchone()[0]
    conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (doc_id,))
    conn.execute(
        "INSERT INTO docs_fts (rowid, title, content, meta) VALUES (?, ?, ?, ?)",
        (doc_id, row.title, row.content, row.meta),
    )
    return doc_id


def touch_doc(
    conn: sqlite3.Connection,
    kind: str,
    source_id: str,
    *,
    mtime_ns: int,
    size: int,
    modified_at: str | None,
) -> None:
    """Same content hash: update mtime_ns/size/modified_at only (no FTS rewrite)."""
    conn.execute(
        "UPDATE docs SET mtime_ns = ?, size = ?, modified_at = ? WHERE kind = ? AND source_id = ?",
        (mtime_ns, size, modified_at, kind, source_id),
    )


def delete_doc(conn: sqlite3.Connection, kind: str, source_id: str) -> bool:
    found = conn.execute("SELECT id FROM docs WHERE kind = ? AND source_id = ?", (kind, source_id)).fetchone()
    if found is None:
        return False
    conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (found[0],))
    conn.execute("DELETE FROM docs WHERE id = ?", (found[0],))
    return True


def doc_state(conn: sqlite3.Connection, root: str) -> dict[str, tuple[int, int, str | None]]:
    """{source_id: (mtime_ns, size, sha256)} of one folder (for the scanner diff)."""
    rows = conn.execute(
        "SELECT source_id, mtime_ns, size, sha256 FROM docs WHERE kind = 'doc' AND root = ?", (root,)
    ).fetchall()
    return {r["source_id"]: (r["mtime_ns"], r["size"], r["sha256"]) for r in rows}


def fingerprints(conn: sqlite3.Connection, kind: str) -> dict[str, str]:
    rows = conn.execute("SELECT source_id, sha256 FROM docs WHERE kind = ?", (kind,)).fetchall()
    return {r["source_id"]: r["sha256"] for r in rows}


def get_doc(conn: sqlite3.Connection, doc_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM docs WHERE id = ?", (doc_id,)).fetchone()


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    """None deletes the key. Caller's transaction."""
    if value is None:
        conn.execute("DELETE FROM meta WHERE key = ?", (key,))
    else:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


# --- search ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Hit:
    id: int
    kind: str
    title: str
    snippet: str
    score: float
    modified_at: str | None
    meta_json: dict
    root: str | None
    path: str | None


_PHASE1 = """
SELECT d.id, bm25(docs_fts, {w}) AS bm
FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid
WHERE docs_fts MATCH ? AND d.kind IN ({kinds})
ORDER BY bm, d.modified_at DESC, d.id
LIMIT ? OFFSET ?
"""

_PHASE2 = """
SELECT d.id, d.kind, d.title, d.modified_at, d.meta_json, d.root, d.path,
       snippet(docs_fts, -1, char(2), char(3), '…', {tokens}) AS snippet
FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid
WHERE docs_fts MATCH ? AND docs_fts.rowid IN ({ids})
"""


@contextlib.contextmanager
def _read_txn(conn: sqlite3.Connection) -> Iterator[None]:
    if conn.in_transaction:
        yield
        return
    conn.execute("BEGIN")
    try:
        yield
    finally:
        if conn.in_transaction:
            conn.execute("COMMIT")


def search(
    conn: sqlite3.Connection, parsed: ParsedQuery, *, kinds: frozenset[str], limit: int, offset: int
) -> tuple[list[Hit], bool]:
    """Returns (hits, has_more). Phase 1 ranks ids; phase 2 computes snippets for at most ``limit`` ids."""
    limit = max(1, min(limit, MAX_LIMIT))
    offset = max(0, min(offset, MAX_OFFSET))
    if not kinds:
        return [], False
    phase1 = _PHASE1.format(w=", ".join(str(w) for w in BM25_WEIGHTS), kinds=db.placeholders(len(kinds)))
    try:
        with _read_txn(conn):
            ranked = conn.execute(phase1, (parsed.match, *sorted(kinds), limit + 1, offset)).fetchall()
            ids = [r["id"] for r in ranked[:limit]]
            details = {}
            if ids:
                phase2 = _PHASE2.format(tokens=SNIPPET_TOKENS, ids=db.placeholders(len(ids)))
                for r in conn.execute(phase2, (parsed.match, *ids)).fetchall():
                    details[r["id"]] = r
    except sqlite3.OperationalError:
        raise QueryError("No se ha podido interpretar la búsqueda.") from None
    hits = []
    for r in ranked[:limit]:
        d = details.get(r["id"])
        if d is None:
            continue
        hits.append(
            Hit(
                id=d["id"],
                kind=d["kind"],
                title=d["title"],
                snippet=d["snippet"],
                score=round(-r["bm"], 3),
                modified_at=d["modified_at"],
                meta_json=json.loads(d["meta_json"]),
                root=d["root"],
                path=d["path"],
            )
        )
    return hits, len(ranked) > limit


def snippet_html(raw: str) -> str:
    """html.escape(raw) with MARK_START/END replaced by <mark>/</mark>."""
    return html.escape(raw).replace(MARK_START, "<mark>").replace(MARK_END, "</mark>")


def snippet_plain(raw: str, mark: str = "*") -> str:
    """Markers replaced by ``mark`` (ntfy, CLI)."""
    return raw.replace(MARK_START, mark).replace(MARK_END, mark)


# --- status ---------------------------------------------------------------------------------------------


def status_counts(conn: sqlite3.Connection) -> dict:
    with _read_txn(conn):  # one snapshot for all the counts
        return _status_counts(conn)


def _status_counts(conn: sqlite3.Connection) -> dict:
    by_kind = {"doc": 0, "email": 0, "event": 0}
    for r in conn.execute("SELECT kind, COUNT(*) AS n FROM docs GROUP BY kind"):
        by_kind[r["kind"]] = r["n"]
    doc_status = {"ok": 0, "name_only": 0, "too_large": 0, "error": 0}
    for r in conn.execute("SELECT status, COUNT(*) AS n FROM docs WHERE kind = 'doc' GROUP BY status"):
        doc_status[r["status"]] = r["n"]
    by_root = {
        r["root"]: r["n"]
        for r in conn.execute("SELECT root, COUNT(*) AS n FROM docs WHERE root IS NOT NULL GROUP BY root")
    }
    last_runs = {}
    for mode in ("night", "queue", "full"):
        row = conn.execute(
            "SELECT * FROM index_runs WHERE mode = ? ORDER BY id DESC LIMIT 1", (mode,)
        ).fetchone()
        last_runs[mode] = dict(row) if row else None
    roots = []
    raw_roots = get_meta(conn, "indexed_roots")
    if raw_roots:
        try:
            parsed = json.loads(raw_roots)
            roots = [str(x) for x in parsed] if isinstance(parsed, list) else []
        except ValueError:
            roots = []
    return {
        "by_kind": by_kind,
        "doc_status": doc_status,
        "truncated": conn.execute("SELECT COUNT(*) FROM docs WHERE truncated = 1").fetchone()[0],
        "by_root": by_root,
        "queue": conn.execute("SELECT COUNT(*) FROM queue").fetchone()[0],
        "last_runs": last_runs,
        "last_reconcile_at": get_meta(conn, "last_reconcile_at"),
        "full_reindex": get_meta(conn, "full_reindex") == "1",
        "reindex_now": get_meta(conn, "reindex_now") == "1",
        "indexed_roots": roots,
    }


@contextlib.contextmanager
def _own_txn(conn: sqlite3.Connection) -> Iterator[None]:
    if conn.in_transaction:
        yield
    else:
        with db.transaction(conn):
            yield


def start_run(conn: sqlite3.Connection, mode: str, now: dt.datetime) -> int:
    with _own_txn(conn):
        cur = conn.execute("INSERT INTO index_runs (mode, started_at) VALUES (?, ?)", (mode, iso_utc(now)))
        return cur.lastrowid


def finish_run(conn: sqlite3.Connection, run_id: int, now: dt.datetime, outcome: str, **counts) -> None:
    unknown = set(counts) - set(_RUN_COUNTS)
    if unknown:
        raise TypeError(f"unknown run counts: {sorted(unknown)}")
    sets = ["finished_at = ?", "outcome = ?", *(f"{k} = ?" for k in counts)]
    with _own_txn(conn):
        conn.execute(
            f"UPDATE index_runs SET {', '.join(sets)} WHERE id = ?",
            (iso_utc(now), outcome, *counts.values(), run_id),
        )
        conn.execute(
            "DELETE FROM index_runs WHERE id NOT IN (SELECT id FROM index_runs ORDER BY id DESC LIMIT ?)",
            (KEEP_RUNS,),
        )
