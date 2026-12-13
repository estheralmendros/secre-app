"""search.run action (specs/local-search/prd4.md section 2): validation, the real runner + rule_runs with
ntfy on a respx route, and the pure format_results."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import time

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from app.rules.model import RuleError, parse_rule
from app.rules.registry import default_registry
from app.search import config as search_config
from app.search import store
from app.search.plugin import BODY_MAX_BYTES, format_results
from app.search.store import DocRow, Hit
from tests.conftest import LOGIN, pair_device

NTFY = "http://127.0.0.1:8002"
NOW = dt.datetime(2026, 12, 13, 9, 0, tzinfo=dt.UTC)
RULE = """\
id: voice
when: voice.search
then:
  - search.run:
      q: "{{ event.data.q }}"
      limit: 5
"""


@pytest.fixture(autouse=True)
def _posix_paths(monkeypatch):
    monkeypatch.setattr(search_config, "_well_formed", lambda path: True)


def parse(params_yaml: str):
    text = f"id: t\nwhen: voice.search\nthen:\n  - search.run: {params_yaml}\n"
    return parse_rule(text, "t.yml", default_registry())


# --- validation --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ("{}", "needs a non-empty string 'q'"),
        ('{q: ""}', "needs a non-empty string 'q'"),
        ("{q: 3}", "needs a non-empty string 'q'"),
        ("yes", "needs a mapping with at least 'q'"),
        ("{q: x, limit: 0}", "'limit' must be an integer from 1 to 20"),
        ("{q: x, limit: 21}", "'limit' must be an integer from 1 to 20"),
        ("{q: x, limit: true}", "'limit' must be an integer from 1 to 20"),
        ("{q: x, limit: '5'}", "'limit' must be an integer from 1 to 20"),
        ("{q: x, kinds: [pdf]}", "'kinds' must be a non-empty list of doc, email, event"),
        ("{q: x, kinds: []}", "'kinds' must be a non-empty list of doc, email, event"),
        ("{q: x, kinds: doc}", "'kinds' must be a non-empty list of doc, email, event"),
        ("{q: x, extra: 1}", "unknown search.run key 'extra'"),
    ],
)
def test_validate_rejects(params, message):
    with pytest.raises(RuleError, match=message):
        parse(params)


@pytest.mark.parametrize(
    "params",
    ['{q: "{{ event.data.q }}"}', "{q: x, limit: 20}", "{q: x, limit: 1, kinds: [doc, email, event]}"],
)
def test_validate_accepts(params):
    parse(params)


def test_registered_with_a_10_second_timeout():
    assert default_registry().get_action("search.run").timeout_s == 10


# --- end to end --------------------------------------------------------------------------------------------


def until(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, "condition not reached in time"
        time.sleep(0.01)


class Env:
    def __init__(self, app, client, conn, clock, route):
        self.app, self.client, self.conn, self.clock, self.route = app, client, conn, clock, route
        self.svc = app.state.services["search"]

    def add(self, row: DocRow) -> int:
        with self.svc.pool.connection() as c, db.transaction(c):
            return store.upsert_doc(c, row, self.clock())

    def fire(self, q) -> dict:
        before = self.conn.execute("SELECT COUNT(*) FROM rule_runs").fetchone()[0]
        r = self.client.post("/api/v1/events", json={"type": "voice.search", "data": {"q": q}})
        assert r.status_code in (200, 201, 202), r.text
        until(
            lambda: self.conn.execute("SELECT COUNT(*) FROM rule_runs WHERE status != 'running'").fetchone()[
                0
            ]
            > before
        )
        row = self.conn.execute("SELECT * FROM rule_runs ORDER BY id DESC LIMIT 1").fetchone()
        return {"status": row["status"], "result": json.loads(row["result"]) if row["result"] else None}


@pytest.fixture
def env(settings, tmp_path, clock, conn):
    folder = tmp_path / "docs"
    folder.mkdir()
    cfg = tmp_path / "search.yml"
    cfg.write_text(f"folders:\n  - name: notas\n    path: {folder.as_posix()}\n")
    s = dataclasses.replace(settings, search_config_path=cfg)
    s.rules_dir.mkdir(parents=True, exist_ok=True)
    (s.rules_dir / "voice.yml").write_text(RULE, encoding="utf-8")
    app = create_app(s, clock=clock)
    with respx.mock:
        route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
        with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
            _, token = pair_device(c, conn, clock)
            c.headers["Authorization"] = f"Bearer {token}"
            e = Env(app, c, conn, clock, route)
            assert e.svc.enabled
            yield e


def seed(env):
    env.add(
        DocRow(
            "doc", "notas/casa/caldera.md", "Caldera: mantenimiento",
            "pedir presupuesto de la revisión de la caldera", "casa/caldera.md",
            "2026-12-11T18:02:44Z", {}, root="notas", path="casa/caldera.md", size=10,
        )
    )  # fmt: skip
    env.add(
        DocRow(
            "email",
            "18234",
            "Presupuesto caldera",
            "",
            "Ana ana@example.com",
            "2026-12-10T08:31:12Z",
            {"sender": "Ana Pérez <ana@example.com>"},
        )
    )
    env.add(
        DocRow(
            "event",
            "primary/abc",
            "Revisión de otra cosa",
            "Casa",
            "",
            "2026-12-17T09:00:00Z",
            {"start": "2026-12-17T09:00:00Z", "all_day": False, "html_link": "https://g.example/e"},
        )
    )


def ntfy_posts(env):
    return [json.loads(c.request.content) for c in env.route.calls]


def test_voice_search_records_the_run_and_notifies(env):
    seed(env)
    env.add(
        DocRow(
            "event", "primary/def", "Revisión caldera", "Casa", "", "2026-12-17T09:00:00Z",
            {"start": "2026-12-17T09:00:00Z", "all_day": False, "html_link": "https://g.example/e2"},
        )
    )  # fmt: skip
    run = env.fire("caldera")
    assert run["status"] == "ok"
    detail = run["result"]["actions"][0]["detail"]
    assert detail["count"] == 3
    by_kind = {h["kind"]: h for h in detail["hits"]}
    assert set(detail["hits"][0]) == {"kind", "id", "title", "url"}
    assert by_kind["doc"]["url"] == f"/api/v1/search/files/{by_kind['doc']['id']}"
    assert by_kind["event"]["url"] == "https://g.example/e2"
    assert by_kind["email"]["url"] is None
    (post,) = ntfy_posts(env)
    assert post["title"] == "Resultados: caldera"
    assert post["tags"] == ["mag"] and post["priority"] == 3
    lines = post["message"].splitlines()
    assert "[Doc] Caldera: mantenimiento · notas/casa/caldera.md" in lines
    assert "[Correo] Presupuesto caldera · Ana Pérez, 10/12" in lines
    assert "[Evento] Revisión caldera · 17/12 10:00" in lines
    assert any(line.startswith("  ") and "*caldera*" in line.lower() for line in lines)


def test_no_hits(env):
    run = env.fire("zzzquux")
    assert run["status"] == "ok"
    assert run["result"]["actions"][0]["detail"] == {"count": 0, "hits": []}
    (post,) = ntfy_posts(env)
    assert post["title"] == "Sin resultados: zzzquux"
    assert post["message"] == "No he encontrado nada para «zzzquux»."


def test_empty_rendered_q_is_an_error_without_notification(env):
    run = env.fire("")
    assert run["status"] == "error"
    assert "invalid query" in json.dumps(run["result"])
    assert ntfy_posts(env) == []


def test_disabled_service_is_an_error_without_notification(env):
    env.svc.enabled = False
    run = env.fire("caldera")
    assert run["status"] == "error"
    assert "search disabled" in json.dumps(run["result"])
    assert ntfy_posts(env) == []


# --- format_results ----------------------------------------------------------------------------------------

MARK = ("\x02", "\x03")


def hit(kind, title, *, id=1, modified="2026-12-10T08:31:12Z", snippet="", root=None, path=None, **meta):
    return Hit(id, kind, title, snippet, 1.0, modified, meta, root, path)


def doc(title="Nota", path="a/b.md", snippet="", id=1):
    return hit("doc", title, id=id, snippet=snippet, root="notas", path=path)


def test_title_truncates_q_to_60_chars():
    q = "x" * 80
    title, _ = format_results(q, [doc()], NOW)
    assert title == "Resultados: " + "x" * 59 + "…"
    title, body = format_results(q, [], NOW)
    assert title == "Sin resultados: " + "x" * 59 + "…" and body == f"No he encontrado nada para «{q}»."


@pytest.mark.parametrize(
    ("h", "line"),
    [
        (doc("Caldera", "casa/c.md"), "[Doc] Caldera · notas/casa/c.md"),
        (hit("email", "Hola", sender="Ana <a@x.es>"), "[Correo] Hola · Ana, 10/12"),
        (hit("email", "Hola", sender="a@x.es"), "[Correo] Hola · a@x.es, 10/12"),
        (
            hit("event", "Cita", start="2026-12-17T09:00:00Z", all_day=False),
            "[Evento] Cita · 17/12 10:00",
        ),
        (
            hit("event", "Cita", start="2026-07-17T09:00:00Z", all_day=False),  # CEST: UTC+2
            "[Evento] Cita · 17/07 11:00",
        ),
        (
            hit("event", "Cita", start="2026-03-29T00:30:00Z", all_day=False),  # DST start day, still CET
            "[Evento] Cita · 29/03 01:30",
        ),
        (
            hit(
                "event", "Cita", start="2026-03-29T01:30:00Z", all_day=False
            ),  # after the 02:00 -> 03:00 jump
            "[Evento] Cita · 29/03 03:30",
        ),
        (
            hit("event", "Vacaciones", start="2026-12-16T23:00:00Z", all_day=True, start_date="2026-12-17"),
            "[Evento] Vacaciones · 17/12 (todo el día)",
        ),
    ],
)
def test_one_line_per_kind(h, line):
    _, body = format_results("q", [h], NOW)
    assert body == line


def test_doc_snippet_second_line_with_marks_and_160_chars():
    snippet = f"…pedir {MARK[0]}presupuesto{MARK[1]} de la {MARK[0]}caldera{MARK[1]} " + "a" * 300
    _, body = format_results("q", [doc(snippet=snippet)], NOW)
    first, second = body.splitlines()
    assert first == "[Doc] Nota · notas/a/b.md"
    assert second.startswith("  …pedir *presupuesto* de la *caldera* aaa")
    assert len(second) == 2 + 160 and second.endswith("…")
    _, other = format_results("q", [hit("email", "Hola", snippet="ignored", sender="a")], NOW)
    assert "ignored" not in other


def test_twenty_long_accented_hits_fit_in_3500_bytes_and_end_with_the_count():
    long = "Revisión de la caldera, instalación y presupuesto ñandú " * 8
    hits = [
        doc(
            title=long, path="año/" + "ó" * 120 + ".md", snippet=f"{MARK[0]}áéíóú{MARK[1]} " + "ü" * 400, id=i
        )
        for i in range(20)
    ]
    _, body = format_results("revisión", hits, NOW)
    assert len(body.encode("utf-8")) <= BODY_MAX_BYTES
    last = body.splitlines()[-1]
    shown = body.count("[Doc]")
    assert 0 < shown < 20
    assert last == f"…y {20 - shown} más"


def test_everything_fits_without_suffix():
    _, body = format_results("q", [doc(id=i) for i in range(3)], NOW)
    assert "más" not in body and body.count("[Doc]") == 3
