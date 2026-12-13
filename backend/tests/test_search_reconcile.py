"""reconcile.py: assistant.db -> search.db mirror of emails and events (prd3 section 3)."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from app import db
from app.search import reconcile
from app.search.query import parse_query
from app.search.store import get_meta, search
from tests.search_fixtures import search_db

NOW = dt.datetime(2026, 12, 9, 7, 0, 0, tzinfo=dt.UTC)


@pytest.fixture
def sconn(tmp_path):
    c = search_db(tmp_path)
    yield c
    c.close()


def add_email(conn, id_, subject="Factura de la luz", name="Ana Pérez", addr="ana@x.es", duplicate_of=None):
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO emails (id, account, uidvalidity, uid, from_addr, from_name, subject, level, reason,"
            " received_at, ingested_at, duplicate_of) VALUES (?, 'casa', 1, ?, ?, ?, ?, 'normal', 'default',"
            " '2026-12-08T10:00:00Z', '2026-12-08T10:01:00Z', ?)",
            (id_, id_, addr, name, subject, duplicate_of),
        )


def add_event(conn, google_id="g1", title="Dentista", location="Calle Mayor 3", attendees=("b@x.es",)):
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO events (calendar_id, google_id, title, location, start_utc, end_utc, attendees,"
            " organizer, html_link, synced_at) VALUES ('primary', ?, ?, ?, '2026-12-10T09:00:00Z',"
            " '2026-12-10T10:00:00Z', ?, 'org@x.es', 'https://cal/x', '2026-12-09T00:00:00Z')",
            (google_id, title, location, json.dumps(list(attendees))),
        )


def run(conn, sconn):
    emails, events = reconcile.read_sources(conn)
    return reconcile.apply(sconn, "email", emails, NOW), reconcile.apply(sconn, "event", events, NOW)


def hits(sconn, word, kind):
    found, _ = search(sconn, parse_query(word), kinds=frozenset({kind}), limit=20, offset=0)
    return found


def test_new_pruned_and_duplicate_emails(conn, sconn):
    add_email(conn, 1)
    add_email(conn, 2, subject="Factura duplicada", duplicate_of=1)
    stats, _ = run(conn, sconn)
    assert stats == {"upserted": 1, "deleted": 0}
    (hit,) = hits(sconn, "factura", "email")
    assert hit.title == "Factura de la luz" and hit.modified_at == "2026-12-08T10:00:00Z"
    assert hit.meta_json == {
        "email_id": 1,
        "account": "casa",
        "sender": "Ana Pérez <ana@x.es>",
        "received_at": "2026-12-08T10:00:00Z",
    }
    assert hits(sconn, "duplicada", "email") == []
    assert [h.title for h in hits(sconn, "ana", "email")] == ["Factura de la luz"]  # meta: from + account
    assert run(conn, sconn)[0] == {"upserted": 0, "deleted": 0}
    with db.transaction(conn):
        conn.execute("DELETE FROM emails")
    assert run(conn, sconn)[0] == {"upserted": 0, "deleted": 1}
    assert hits(sconn, "factura", "email") == []


def test_email_sender_without_name(conn, sconn):
    add_email(conn, 1, name="", addr="solo@x.es")
    run(conn, sconn)
    assert hits(sconn, "factura", "email")[0].meta_json["sender"] == "solo@x.es"


def test_event_resync_with_new_ids_causes_no_upserts(conn, sconn):
    add_event(conn)
    _, stats = run(conn, sconn)
    assert stats == {"upserted": 1, "deleted": 0}
    (hit,) = hits(sconn, "dentista", "event")
    assert hit.modified_at == "2026-12-10T09:00:00Z"
    assert hit.meta_json["calendar_id"] == "primary" and hit.meta_json["html_link"] == "https://cal/x"
    assert hit.meta_json["location"] == "Calle Mayor 3" and hit.meta_json["all_day"] is False
    with db.transaction(conn):
        conn.execute("DELETE FROM events")
    add_event(conn)
    with db.transaction(conn):
        conn.execute("UPDATE events SET id = id + 100")  # a resync gives the rows new ids
    assert run(conn, sconn)[1] == {"upserted": 0, "deleted": 0}
    with db.transaction(conn):
        conn.execute("UPDATE events SET title = 'Dentista Lopez'")
    assert run(conn, sconn)[1] == {"upserted": 1, "deleted": 0}
    assert [h.title for h in hits(sconn, "lopez", "event")] == ["Dentista Lopez"]


def test_event_fields_are_searchable(conn, sconn):
    add_event(conn, location="Calle Mayor 3", attendees=("zoe@x.es",))
    run(conn, sconn)
    assert len(hits(sconn, "mayor", "event")) == 1  # location
    assert len(hits(sconn, "zoe", "event")) == 1  # attendee
    assert len(hits(sconn, "org", "event")) == 1  # organizer


def test_batches_of_200(conn, sconn):
    for i in range(1, 451):
        add_email(conn, i, subject=f"Asunto {i}")
    emails, _ = reconcile.read_sources(conn)
    assert reconcile.apply(sconn, "email", emails, NOW) == {"upserted": 450, "deleted": 0}
    assert sconn.execute("SELECT COUNT(*) FROM docs WHERE kind = 'email'").fetchone()[0] == 450
    assert reconcile.apply(sconn, "email", emails[:10], NOW) == {"upserted": 0, "deleted": 440}


def test_reconcile_leaves_assistant_db_untouched(conn, sconn, settings):
    add_email(conn, 1)
    add_event(conn)
    observer = db.connect(settings.db_path)
    before_version = observer.execute("PRAGMA data_version").fetchone()[0]
    before_migrations = [tuple(r) for r in observer.execute("SELECT * FROM schema_migrations")]
    run(conn, sconn)
    reconcile.mark_reconciled(sconn, NOW)
    assert observer.execute("PRAGMA data_version").fetchone()[0] == before_version
    assert [tuple(r) for r in observer.execute("SELECT * FROM schema_migrations")] == before_migrations
    assert observer.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger'").fetchone()[0] == 0
    observer.close()
    assert get_meta(sconn, "last_reconcile_at") == "2026-12-09T07:00:00Z"


def test_apply_rejects_unknown_kind(sconn):
    with pytest.raises(ValueError):
        reconcile.apply(sconn, "doc", [], NOW)


def test_email_and_event_text_has_no_snippet_markers(conn, sconn):
    add_email(conn, 1, subject="Fac\x02tura\x03 luz", name="An\x02a", addr="ana@x.es")
    add_event(conn, title="Den\x03tista", location="Ca\x02lle", attendees=("b\x02@x.es",))
    run(conn, sconn)
    rows = sconn.execute(
        "SELECT d.title, f.title, f.content, f.meta FROM docs d JOIN docs_fts f ON f.rowid = d.id"
    )
    for row in rows:
        assert not any(c in "".join(row) for c in "\x02\x03")
    (hit,) = hits(sconn, "factura", "email")
    assert hit.title == "Factura luz"
    assert [h.title for h in hits(sconn, "dentista", "event")] == ["Dentista"]
