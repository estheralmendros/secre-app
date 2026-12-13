"""store.py: search.db open/upsert/delete, ranked two-phase search, snippets, status reads."""

from __future__ import annotations

import datetime as dt
import re
import sqlite3

import pytest

from app import db
from app.search.query import QueryError, parse_query
from app.search.store import (
    DocRow,
    delete_doc,
    doc_state,
    fingerprints,
    finish_run,
    fts5_available,
    get_doc,
    get_meta,
    search,
    set_meta,
    snippet_html,
    snippet_plain,
    start_run,
    status_counts,
    touch_doc,
    upsert_doc,
)
from tests.search_fixtures import search_db

NOW = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)
ALL = frozenset({"doc", "email", "event"})


def doc(source_id="n/a.md", title="t", content="", meta="", **kw) -> DocRow:
    kw.setdefault("root", "n")
    kw.setdefault("path", source_id.split("/", 1)[-1])
    kw.setdefault("modified_at", "2026-12-01T00:00:00Z")
    return DocRow("doc", source_id, title, content, meta, meta_json=kw.pop("meta_json", {}), **kw)


def email(source_id, title="", content="", meta="", modified="2026-12-01T00:00:00Z") -> DocRow:
    return DocRow("email", source_id, title, content, meta, modified, {"from": "x"})


def add(conn, row):
    with db.transaction(conn):
        return upsert_doc(conn, row, NOW)


def run(conn, text, kinds=ALL, limit=20, offset=0):
    return search(conn, parse_query(text), kinds=kinds, limit=limit, offset=offset)


@pytest.fixture
def conn(tmp_path):
    c = search_db(tmp_path)
    yield c
    c.close()


def test_fts5_available_and_patched(monkeypatch):
    assert fts5_available() is True

    def boom(*a, **k):
        raise sqlite3.OperationalError("no such module: fts5")

    real = sqlite3.connect

    def fake(*a, **k):
        c = real(*a, **k)

        class Wrap:
            def execute(self, sql, *args):
                if "fts5" in sql:
                    boom()
                return c.execute(sql, *args)

            def close(self):
                c.close()

        return Wrap()

    monkeypatch.setattr(sqlite3, "connect", fake)
    assert fts5_available() is False


def test_open_search_db_is_migrated_and_reopenable(tmp_path):
    c = search_db(tmp_path)
    assert db.schema_version(c) == 1
    c.close()
    c2 = search_db(tmp_path)
    assert db.schema_version(c2) == 1
    c2.close()


def test_upsert_twice_keeps_one_row_and_new_content_matches(conn):
    a = add(conn, doc(content="caldera vieja", sha256="1"))
    b = add(conn, doc(content="lavadora nueva", sha256="2"))
    assert a == b
    assert conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM docs_fts").fetchone()[0] == 1
    assert run(conn, "lavadora")[0][0].id == a
    assert run(conn, "caldera")[0] == []
    assert fingerprints(conn, "doc") == {"n/a.md": "2"}


def test_delete_doc_removes_both_rows(conn):
    add(conn, doc(content="caldera"))
    with db.transaction(conn):
        assert delete_doc(conn, "doc", "n/a.md") is True
        assert delete_doc(conn, "doc", "n/a.md") is False
    assert conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM docs_fts").fetchone()[0] == 0


def test_touch_doc_and_doc_state_and_get_doc(conn):
    i = add(conn, doc(mtime_ns=5, size=7, sha256="h", truncated=True, status="ok"))
    add(conn, doc("other/b.md", root="other", mtime_ns=1, size=1, sha256=None))
    with db.transaction(conn):
        touch_doc(conn, "doc", "n/a.md", mtime_ns=9, size=10, modified_at="2026-12-05T00:00:00Z")
    assert doc_state(conn, "n") == {"n/a.md": (9, 10, "h")}
    assert get_doc(conn, i)["modified_at"] == "2026-12-05T00:00:00Z"
    with db.transaction(conn):
        touch_doc(conn, "doc", "n/a.md", mtime_ns=9, size=10, modified_at=None)
    assert get_doc(conn, i)["modified_at"] is None
    row = get_doc(conn, i)
    assert row["truncated"] == 1 and row["indexed_at"] == "2026-12-09T07:00:00Z"
    assert get_doc(conn, 9999) is None


def test_meta_roundtrip(conn):
    assert get_meta(conn, "k") is None
    with db.transaction(conn):
        set_meta(conn, "k", "v")
        set_meta(conn, "k", "w")
    assert get_meta(conn, "k") == "w"
    with db.transaction(conn):
        set_meta(conn, "k", None)
    assert get_meta(conn, "k") is None


def test_accent_and_case_folding(conn):
    add(conn, doc("n/1.md", title="Reuniones semanales"))
    add(conn, doc("n/2.md", title="Acta de la reunión"))
    hits, _ = run(conn, "REUNION")
    assert {h.title for h in hits} == {"Reuniones semanales", "Acta de la reunión"}
    hits, _ = run(conn, '"acta de la reunion"')
    assert [h.title for h in hits] == ["Acta de la reunión"]


def test_title_ranks_above_content(conn):
    for i in range(10):  # a rare term, so bm25 idf is not zero
        add(conn, doc(f"n/f{i}.md", title="relleno", content="nada"))
    add(conn, doc("n/b.md", title="otra cosa", content="la caldera falla"))
    a = add(conn, doc("n/a.md", title="caldera", content="otra cosa"))
    hits, _ = run(conn, "caldera")
    assert hits[0].id == a and hits[0].score > hits[1].score


def test_exclusion(conn):
    add(conn, doc("n/a.md", content="caldera factura"))
    b = add(conn, doc("n/b.md", content="caldera revision"))
    assert [h.id for h in run(conn, "caldera -factura")[0]] == [b]


def test_snippet_has_marks_and_hit_fields(conn):
    add(conn, doc("n/a.md", title="Notas", content="la caldera del sótano", meta_json={"a": "é"}))
    (hit,), more = run(conn, "caldera")
    assert more is False
    assert "\x02caldera\x03" in hit.snippet
    assert hit.kind == "doc" and hit.root == "n" and hit.path == "a.md"
    assert hit.meta_json == {"a": "é"} and hit.modified_at == "2026-12-01T00:00:00Z"
    assert isinstance(hit.score, float) and hit.score == round(hit.score, 3)


def test_kinds_limit_offset(conn):
    for i in range(3):
        add(conn, email(str(i), title="caldera", modified=f"2026-12-0{i + 1}T00:00:00Z"))
    add(conn, doc("n/a.md", title="caldera"))
    assert {h.kind for h in run(conn, "caldera", kinds=frozenset({"email"}))[0]} == {"email"}
    hits, more = run(conn, "caldera", kinds=frozenset({"email"}), limit=2)
    assert len(hits) == 2 and more is True
    hits, more = run(conn, "caldera", kinds=frozenset({"email"}), limit=2, offset=2)
    assert len(hits) == 1 and more is False
    assert run(conn, "caldera", kinds=frozenset())[0] == []


def test_ties_ordered_by_modified_desc(conn):
    ids = [
        add(conn, email(str(i), title="caldera", modified=f"2026-12-0{i + 1}T00:00:00Z")) for i in range(3)
    ]
    assert [h.id for h in run(conn, "caldera")[0]] == ids[::-1]


def test_two_phases_snippet_for_at_most_limit_rows(conn):
    for i in range(300):
        add(conn, doc(f"n/{i}.md", title=f"doc {i}", content="la caldera"))
    statements = []
    conn.set_trace_callback(statements.append)
    hits, more = run(conn, "caldera", limit=5)
    conn.set_trace_callback(None)
    assert len(hits) == 5 and more is True
    snippet_sql = [s for s in statements if "snippet(" in s]
    assert len(snippet_sql) == 1
    in_list = re.search(r"rowid IN \(([^)]*)\)", snippet_sql[0]).group(1)
    assert len(in_list.split(",")) == 5
    ranked = [s for s in statements if "bm25(" in s and "snippet(" not in s]
    assert len(ranked) == 1
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True)


def test_operational_error_becomes_query_error(conn):
    from app.search.query import ParsedQuery

    with pytest.raises(QueryError, match="No se ha podido interpretar"):
        search(conn, ParsedQuery(("x",), (), '"unterminated'), kinds=ALL, limit=5, offset=0)


def test_snippet_helpers():
    raw = "<a> \x02Reunión\x03 &"
    assert snippet_html(raw) == "&lt;a&gt; <mark>Reunión</mark> &amp;"
    assert snippet_plain(raw) == "<a> *Reunión* &"
    assert snippet_plain(raw, "_") == "<a> _Reunión_ &"


def test_status_counts_empty_and_filled(conn):
    s = status_counts(conn)
    assert s["by_kind"] == {"doc": 0, "email": 0, "event": 0}
    assert s["doc_status"] == {"ok": 0, "name_only": 0, "too_large": 0, "error": 0}
    assert s["last_runs"] == {"night": None, "queue": None, "full": None}
    assert s["queue"] == 0 and s["indexed_roots"] == []
    assert s["full_reindex"] is False and s["reindex_now"] is False and s["last_reconcile_at"] is None
    add(conn, doc("n/a.md", truncated=True))
    add(conn, doc("n/b.md", status="error", error="boom"))
    add(conn, email("1"))
    with db.transaction(conn):
        conn.execute("INSERT INTO queue VALUES ('n/c.md', 'n', 'c.md', 'x')")
        set_meta(conn, "indexed_roots", '["n", "m"]')
        set_meta(conn, "full_reindex", "1")
        set_meta(conn, "last_reconcile_at", "2026-12-09T07:00:00Z")
    rid = start_run(conn, "night", NOW)
    finish_run(conn, rid, NOW, "ok", files_seen=3, detail="d")
    s = status_counts(conn)
    assert s["by_kind"] == {"doc": 2, "email": 1, "event": 0}
    assert s["doc_status"]["ok"] == 1 and s["doc_status"]["error"] == 1
    assert s["truncated"] == 1 and s["by_root"] == {"n": 2} and s["queue"] == 1
    assert s["indexed_roots"] == ["n", "m"] and s["full_reindex"] is True
    assert s["last_reconcile_at"] == "2026-12-09T07:00:00Z"
    night = s["last_runs"]["night"]
    assert night["outcome"] == "ok" and night["files_seen"] == 3 and night["detail"] == "d"
    assert night["finished_at"] == "2026-12-09T07:00:00Z"


def test_finish_run_keeps_last_30(conn):
    ids = []
    for _ in range(35):
        rid = start_run(conn, "queue", NOW)
        finish_run(conn, rid, NOW, "ok")
        ids.append(rid)
    left = [r[0] for r in conn.execute("SELECT id FROM index_runs ORDER BY id")]
    assert left == ids[-30:]


def test_finish_run_rejects_unknown_count(conn):
    rid = start_run(conn, "full", NOW)
    with pytest.raises(TypeError):
        finish_run(conn, rid, NOW, "ok", bogus=1)


def test_status_counts_reads_one_snapshot(conn):
    seen = []
    conn.set_trace_callback(seen.append)
    status_counts(conn)
    conn.set_trace_callback(None)
    assert seen[0] == "BEGIN" and seen[-1] == "COMMIT"
    assert not conn.in_transaction
