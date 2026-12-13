"""End to end: folder + emails + events -> night run -> reconcile -> API query -> queue; no content in logs
(specs/local-search/prd5.md section 5)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from app.search import config as search_config
from app.search import indexer, reconcile, scanner
from tests.conftest import LOGIN, pair_device
from tests.search_fixtures import make_docx, make_pdf

T0 = dt.datetime(2026, 12, 9, 7, 0, 0, tzinfo=dt.UTC)
SECRET = "zx-SECRETO-contenido"


class Tick:
    """Injected ``now_fn`` for the indexer: advances one second per call."""

    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> dt.datetime:
        self.t += dt.timedelta(seconds=1)
        return self.t


@pytest.fixture(autouse=True)
def _posix_paths(monkeypatch):
    monkeypatch.setattr(search_config, "_well_formed", lambda path: True)
    scanner._forbidden_logged.clear()


class Env:
    def __init__(self, app, client, svc, folder, conn):
        self.app, self.client, self.svc, self.folder, self.conn = app, client, svc, folder, conn
        self.tick = Tick()

    def night(self):
        with self.svc.pool.connection() as sconn:
            return indexer.run_night(sconn, self.svc.config, self.tick)

    def queue(self, rel: str):
        with self.svc.pool.connection() as sconn:
            with db.transaction(sconn):
                sconn.execute(
                    "INSERT OR REPLACE INTO queue (source_id, root, path, queued_at)"
                    " VALUES (?, 'notas', ?, ?)",
                    (f"notas/{rel}", rel, "2026-12-09T06:00:00Z"),
                )
            return indexer.run_queue(sconn, self.svc.config, self.tick)

    def reconcile(self):
        emails, events = reconcile.read_sources(self.conn)
        with self.svc.pool.connection() as sconn:
            reconcile.apply(sconn, "email", emails, T0)
            reconcile.apply(sconn, "event", events, T0)

    def search(self, q: str) -> dict[str, list[dict]]:
        r = self.client.get("/api/v1/search", params={"q": q})
        assert r.status_code == 200, r.text
        by_kind: dict[str, list[dict]] = {}
        for h in r.json()["hits"]:
            by_kind.setdefault(h["kind"], []).append(h)
        return by_kind


@pytest.fixture
def env(settings, tmp_path, clock, conn):
    folder = tmp_path / "docs"
    folder.mkdir()
    cfg = tmp_path / "search.yml"
    cfg.write_text(f"folders:\n  - name: notas\n    path: {folder.as_posix()}\n")
    app = create_app(dataclasses.replace(settings, search_config_path=cfg), clock=clock)
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        _, token = pair_device(c, conn, clock)
        c.headers["Authorization"] = f"Bearer {token}"
        svc = app.state.services["search"]
        assert svc.enabled
        yield Env(app, c, svc, folder, conn)


def add_email(conn, subject: str) -> None:
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO emails (id, account, uidvalidity, uid, from_addr, from_name, subject, level, reason,"
            " received_at, ingested_at) VALUES (1, 'casa', 1, 1, 'ana@x.es', 'Ana', ?, 'normal', 'default',"
            " '2026-12-08T10:00:00Z', '2026-12-08T10:01:00Z')",
            (subject,),
        )


def add_event(conn, title: str) -> None:
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO events (calendar_id, google_id, title, location, start_utc, end_utc, attendees,"
            " organizer, html_link, synced_at) VALUES ('primary', 'g1', ?, 'Casa', '2026-12-10T09:00:00Z',"
            " '2026-12-10T10:00:00Z', ?, 'org@x.es', 'https://cal/x', '2026-12-09T00:00:00Z')",
            (title, json.dumps([])),
        )


def bump(path: Path, seconds: int = 10) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + seconds * 10**9))


def test_night_reconcile_query_then_queue_update(env):
    (env.folder / "a.md").write_text("# Notas\nrevisión de la caldera pendiente", encoding="utf-8")
    (env.folder / "b.txt").write_text("nada relevante", encoding="utf-8")
    make_pdf(env.folder / "c.pdf", ["texto del pdf sin relación"])
    make_docx(env.folder / "d.docx", ["texto del docx sin relación"])
    add_email(env.conn, "Presupuesto caldera")
    add_event(env.conn, "Revisión caldera")

    assert env.night()["outcome"] == "ok"
    env.reconcile()

    hits = env.search("caldera")
    assert [h["title"] for h in hits["doc"]] and "a.md" in hits["doc"][0]["meta"]["path"]
    assert [h["title"] for h in hits["email"]] == ["Presupuesto caldera"]
    assert [h["title"] for h in hits["event"]] == ["Revisión caldera"]
    assert env.search("pdf")["doc"] and env.search("docx")["doc"]

    target = env.folder / "a.md"
    target.write_text("# Notas\ncambio de jirafa", encoding="utf-8")
    bump(target)
    assert env.queue("a.md")["outcome"] == "ok"

    assert [h["meta"]["path"] for h in env.search("jirafa")["doc"]] == ["a.md"]
    assert "doc" not in env.search("caldera")


def test_document_text_never_reaches_the_logs(env, caplog):
    caplog.set_level(logging.DEBUG)
    (env.folder / "secreto.md").write_text(f"# Informe\n{SECRET} del informe", encoding="utf-8")
    add_email(env.conn, "Correo de prueba")
    add_event(env.conn, "Evento de prueba")

    env.night()
    env.reconcile()
    (env.folder / "secreto.md").write_text(f"# Informe\n{SECRET} editado", encoding="utf-8")
    bump(env.folder / "secreto.md")
    env.queue("secreto.md")

    r = env.client.get("/api/v1/search", params={"q": "secreto"})
    assert r.status_code == 200
    hit = r.json()["hits"][0]
    assert "<mark>SECRETO</mark>-contenido" in hit["snippet"]
    assert env.client.get("/api/v1/search/status").status_code == 200
    assert env.client.get(hit["url"]).status_code == 200
    assert env.client.get(hit["url"], params={"download": "true"}).status_code == 200

    assert SECRET not in caplog.text
