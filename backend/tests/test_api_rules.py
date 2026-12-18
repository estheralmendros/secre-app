"""Rules and runs API (prd2 section 9) plus the API-level criteria of sections 4, 7 and the e2e story."""

from __future__ import annotations

import asyncio
import json
import threading
import time

import httpx
import respx

from app.api import rules as rules_api
from app.bus import Event
from app.rules.runner import insert_rule_event, insert_rule_run
from tests.conftest import DEFAULT_NOW
from tests.rules_helpers import EXAMPLE_IDS

NTFY = "http://127.0.0.1:8002"
YAML = {"Content-Type": "application/yaml"}


def sched_rule(rid="manana", cron="30 7 * * *", extra="", when_extra=""):
    return (
        f'id: {rid}\n{extra}when:\n  schedule:\n    cron: "{cron}"\n    timezone: Europe/Madrid\n{when_extra}'
        "then:\n  - notify: {title: hola}\n"
    )


def put(c, rid, text, headers=YAML):
    return c.put(f"/api/v1/rules/{rid}", content=text.encode(), headers=headers)


def by_id(c):
    return {r["id"]: r for r in c.get("/api/v1/rules").json()["rules"]}


def until(fn, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.05)
    return fn()


# --- GET / PUT / toggle ------------------------------------------------------------------------------


def test_seeded_example_rule_item_shape(paired_client):
    body = paired_client.get("/api/v1/rules").json()
    assert body["invalid"] == []
    (item,) = (r for r in body["rules"] if r["id"] == "ejemplo-buenos-dias")
    assert item["id"] == "ejemplo-buenos-dias" and item["when"] == "schedule"
    assert item["file"] == "ejemplo-buenos-dias.yml"
    assert item["enabled"] is True and item["dry_run"] is True
    assert item["priority"] == 0 and item["stop"] is False
    assert item["next_run"] == "2026-12-09T07:00:00Z"  # 08:00 Madrid, clock is 07:00Z
    assert item["source"].startswith("# Ejemplo")


def test_put_new_scheduled_rule_is_201_and_listed_with_next_run(paired_client, settings):
    r = put(paired_client, "manana", sched_rule())
    assert r.status_code == 201
    assert r.json()["rule"]["next_run"] == "2026-12-10T06:30:00Z"
    assert r.json()["rule"]["source"] == sched_rule()
    listed = by_id(paired_client)["manana"]
    assert listed["next_run"] == "2026-12-10T06:30:00Z"
    assert (settings.rules_dir / "manana.yml").read_text(encoding="utf-8") == sched_rule()
    assert put(paired_client, "manana", sched_rule(extra="priority: 3\n")).status_code == 200


def test_put_reserved_names_is_422(paired_client, settings):
    for rid in ("context", "commands"):
        r = put(paired_client, rid, sched_rule(rid))
        assert r.status_code == 422
        assert "reserved" in r.text
        path = settings.rules_dir / f"{rid}.yml"  # context.yml exists: the lifespan seeds it
        assert not path.exists() or "notify: {title: hola}" not in path.read_text(encoding="utf-8")


def test_put_invalid_yaml_is_422_and_the_file_is_unchanged(paired_client, settings):
    put(paired_client, "manana", sched_rule())
    before = (settings.rules_dir / "manana.yml").read_bytes()
    bad = sched_rule().replace("then:", "then2:")
    r = put(paired_client, "manana", bad)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "RULE_INVALID" and err["message"] == "La regla no es válida."
    assert set(err["details"]) == {"error", "line"} and err["details"]["error"]
    assert (settings.rules_dir / "manana.yml").read_bytes() == before
    assert put(paired_client, "nuevo", "id: [x\n").status_code == 422
    assert not (settings.rules_dir / "nuevo.yml").exists()


def test_put_id_mismatch_and_bad_path_id(paired_client, settings):
    r = put(paired_client, "otra", sched_rule("manana"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_ID_MISMATCH"
    assert not (settings.rules_dir / "otra.yml").exists()
    assert put(paired_client, "Bad_Id", sched_rule()).status_code == 422
    assert put(paired_client, "-x", sched_rule()).status_code == 422


def test_put_content_type_and_size_limits(paired_client):
    assert put(paired_client, "manana", sched_rule(), {"Content-Type": "text/plain"}).status_code == 201
    r = put(paired_client, "m2", sched_rule("m2"), {"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    big = "# " + "x" * (64 * 1024) + "\n" + sched_rule("m3")
    r = put(paired_client, "m3", big)
    assert r.status_code == 413 and r.json()["error"]["code"] == "BODY_TOO_LARGE"
    r = paired_client.put("/api/v1/rules/m4", content=b"\xff\xfe", headers=YAML)
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_INVALID"


def test_toggle_twice_restores_the_original_bytes(paired_client, settings):
    text = "# keep me\n" + sched_rule(extra="enabled: true\n")
    put(paired_client, "manana", text)
    path = settings.rules_dir / "manana.yml"
    r = paired_client.post("/api/v1/rules/manana/toggle")
    assert r.status_code == 200 and r.json()["rule"]["enabled"] is False
    assert r.json()["rule"]["next_run"] is None
    assert path.read_bytes() != text.encode()
    r = paired_client.post("/api/v1/rules/manana/toggle")
    assert r.json()["rule"]["enabled"] is True and r.json()["rule"]["next_run"]
    assert path.read_bytes() == text.encode()


def test_toggle_unknown_is_404_and_invalid_file_is_409(paired_client, settings):
    r = paired_client.post("/api/v1/rules/nada/toggle")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    (settings.rules_dir / "roto.yml").write_text("id: roto\nwhen: x\nthen: nope\n", encoding="utf-8")
    assert until(lambda: paired_client.get("/api/v1/rules").json()["invalid"])
    r = paired_client.post("/api/v1/rules/roto/toggle")
    assert r.status_code == 409 and r.json()["error"]["code"] == "RULE_INVALID_FILE"
    assert r.json()["error"]["message"] == "Corrige el fichero de la regla antes de activarla o desactivarla."


def test_toggle_right_after_saving_invalid_yaml_is_409_not_404(paired_client, settings):
    put(paired_client, "manana", sched_rule())
    # hand edit that the watcher has not seen yet: set_enabled's own reload finds the file invalid
    (settings.rules_dir / "manana.yml").write_text("id: manana\nwhen: x\nthen: nope\n", encoding="utf-8")
    r = paired_client.post("/api/v1/rules/manana/toggle")
    assert r.status_code == 409 and r.json()["error"]["code"] == "RULE_INVALID_FILE"


def test_sorted_by_priority_desc_then_id(paired_client):
    put(paired_client, "b", sched_rule("b", extra="priority: 5\n"))
    put(paired_client, "a", sched_rule("a", extra="priority: 5\n"))
    put(paired_client, "z", sched_rule("z", extra="priority: 9\n"))
    assert [r["id"] for r in paired_client.get("/api/v1/rules").json()["rules"]] == [
        "correo-vip",  # the only shipped rule with a priority above 0
        "z",
        "a",
        "b",
        *(i for i in EXAMPLE_IDS if i != "correo-vip"),
    ]


# --- section 4 / 7 at API level ----------------------------------------------------------------------


def test_file_saved_on_disk_is_listed_within_2s_and_invalid_goes_to_invalid(paired_client, settings):
    time.sleep(0.3)  # watcher armed
    (settings.rules_dir / "ext.yml").write_text(sched_rule("ext"), encoding="utf-8")
    assert until(lambda: "ext" in by_id(paired_client), 2.0)
    (settings.rules_dir / "roto.yml").write_text("id: roto\nwhen: [\n", encoding="utf-8")
    assert until(lambda: paired_client.get("/api/v1/rules").json()["invalid"], 2.0)
    body = paired_client.get("/api/v1/rules").json()
    (inv,) = body["invalid"]
    assert inv["file"] == "roto.yml" and inv["error"] and inv["source"].startswith("id: roto")
    assert {"ext", "ejemplo-buenos-dias"} <= set(by_id(paired_client))


def test_put_then_watcher_event_is_exactly_one_scheduler_rebuild(app, paired_client):
    calls = []

    async def counter(ruleset):
        calls.append(len(ruleset.rules))

    app.state.ruleset_hooks.append(counter)
    time.sleep(0.3)
    assert put(paired_client, "manana", sched_rule()).status_code == 201
    time.sleep(1.5)  # the watcher fires and rescans: identical hashes
    assert len(calls) == 1


def test_rule_disable_and_a_concurrent_put_both_complete(paired_client, app):
    put(paired_client, "target", sched_rule("target"))
    put(
        paired_client,
        "switch",
        "id: switch\nwhen: switch.go\nthen:\n  - rule.disable: target\n",
    )
    out = {}

    def concurrent_put():
        out["r"] = put(paired_client, "other", sched_rule("other"))

    t = threading.Thread(target=concurrent_put)
    t.start()
    ev = Event(type="switch.go", ts=DEFAULT_NOW, device_id=None, data={})
    paired_client.portal.call(app.state.runner.handle_event, ev)
    t.join(10)
    assert out["r"].status_code == 201
    rules = by_id(paired_client)
    assert rules["target"]["enabled"] is False and "other" in rules


def test_put_replaces_the_job_and_disabled_rules_have_none(app, paired_client):
    sched = app.state.scheduler
    put(paired_client, "manana", sched_rule(cron="30 7 * * *"))
    first = by_id(paired_client)["manana"]["next_run"]
    assert sched.rule_job_ids().count("rule:manana") == 1
    put(paired_client, "manana", sched_rule(cron="45 9 * * *"))
    second = by_id(paired_client)["manana"]["next_run"]
    assert second != first and second.endswith("08:45:00Z")
    assert sched.rule_job_ids().count("rule:manana") == 1
    paired_client.post("/api/v1/rules/manana/toggle")
    assert "rule:manana" not in sched.rule_job_ids()
    assert by_id(paired_client)["manana"]["next_run"] is None


# --- runs ---------------------------------------------------------------------------------------------


def seed_runs(conn, n, rule="r"):
    ev = Event(type="x.y", ts=DEFAULT_NOW, device_id=None, data={"k": 1})
    eid = insert_rule_event(conn, ev, DEFAULT_NOW)
    for i in range(n):
        insert_rule_run(
            conn,
            rule=rule if i % 2 == 0 or rule != "r" else "other",
            event_id=eid,
            status="ok",
            ts=DEFAULT_NOW,
            result={"actions": [], "would_stop": False},
        )


def test_runs_pagination_120_rows_three_pages(paired_client, conn):
    seed_runs(conn, 120, rule="x")
    seen, before = [], None
    for expected in (50, 50, 20):
        url = "/api/v1/runs?limit=50" + (f"&before={before}" if before else "")
        body = paired_client.get(url).json()
        assert len(body["runs"]) == expected
        seen += [r["id"] for r in body["runs"]]
        before = body["next_before"]
    assert before is None
    assert len(set(seen)) == 120 and seen == sorted(seen, reverse=True)


def test_runs_item_shape_filter_and_limit_bounds(paired_client, conn):
    seed_runs(conn, 4)
    runs = paired_client.get("/api/v1/runs?rule=other").json()["runs"]
    assert len(runs) == 2 and all(r["rule"] == "other" for r in runs)
    run = runs[0]
    assert set(run) == {
        "id",
        "rule",
        "ts",
        "status",
        "dry_run",
        "late",
        "skipped_by",
        "error",
        "event",
        "result",
    }
    assert run["event"] == {"type": "x.y", "ts": "2026-12-09T07:00:00Z", "device_id": None, "data": {"k": 1}}
    assert run["dry_run"] is False and run["late"] is False and run["ts"] == "2026-12-09T07:00:00Z"
    assert run["result"] == {"actions": [], "would_stop": False}
    assert [r["id"] for r in paired_client.get("/api/v1/runs").json()["runs"]] == [4, 3, 2, 1]
    for bad in ("limit=0", "limit=201", "limit=x", "before=x"):
        assert paired_client.get(f"/api/v1/runs?{bad}").status_code == 422
    assert paired_client.get("/api/v1/runs?rule=none").json() == {"runs": [], "next_before": None}


def seed_statuses(conn, statuses, rule="r"):
    ev = Event(type="x.y", ts=DEFAULT_NOW, device_id=None, data={})
    eid = insert_rule_event(conn, ev, DEFAULT_NOW)
    for st in statuses:
        insert_rule_run(conn, rule=rule, event_id=eid, status=st, ts=DEFAULT_NOW, dry_run=st == "dry_run")


def test_runs_status_filter_combines_with_rule_and_before(paired_client, conn):
    seed_statuses(conn, ["ok", "no_match", "error", "dry_run", "skipped", "ok"])
    seed_statuses(conn, ["ok", "no_match"], rule="z")
    get = paired_client.get
    assert [r["id"] for r in get("/api/v1/runs?status=ok,error,dry_run").json()["runs"]] == [7, 6, 4, 3, 1]
    assert [r["id"] for r in get("/api/v1/runs?status=no_match").json()["runs"]] == [8, 2]
    assert [r["id"] for r in get("/api/v1/runs?status=ok&rule=z").json()["runs"]] == [7]
    assert [r["id"] for r in get("/api/v1/runs?status=ok,error&before=6").json()["runs"]] == [3, 1]
    page = get("/api/v1/runs?status=ok,error,dry_run&limit=2").json()
    assert [r["id"] for r in page["runs"]] == [7, 6] and page["next_before"] == 6
    page = get("/api/v1/runs?status=ok,error,dry_run&limit=2&before=6").json()
    assert [r["id"] for r in page["runs"]] == [4, 3] and page["next_before"] == 3
    assert len(get("/api/v1/runs").json()["runs"]) == 8


def test_runs_status_filter_rejects_unknown_values(paired_client):
    for bad in ("bogus", "ok,bogus", "", "ok,,error"):
        r = paired_client.get("/api/v1/runs", params={"status": bad})
        assert r.status_code == 422, bad
        body = r.json()["error"]
        assert body["code"] == "VALIDATION_ERROR" and "status" in body["details"]["fields"]


# --- last_run -----------------------------------------------------------------------------------------


def test_last_run_is_the_newest_run_that_did_something(paired_client, conn):
    seed_statuses(conn, ["ok", "error", "no_match", "skipped"], rule="ejemplo-buenos-dias")
    item = by_id(paired_client)["ejemplo-buenos-dias"]
    assert item["last_run"] == {"id": 2, "ts": "2026-12-09T07:00:00Z", "status": "error", "dry_run": False}
    seed_statuses(conn, ["ok", "no_match"], rule="ejemplo-buenos-dias")
    assert by_id(paired_client)["ejemplo-buenos-dias"]["last_run"]["id"] == 5


def test_last_run_flags_dry_runs_and_is_null_when_never_run(paired_client, conn):
    seed_statuses(conn, ["dry_run", "no_match"], rule="ejemplo-buenos-dias")
    rules = by_id(paired_client)
    assert rules["ejemplo-buenos-dias"]["last_run"]["status"] == "dry_run"
    assert rules["ejemplo-buenos-dias"]["last_run"]["dry_run"] is True
    others = [r for rid, r in rules.items() if rid != "ejemplo-buenos-dias"]
    assert others and all(r["last_run"] is None for r in others)
    seed_statuses(conn, ["no_match", "skipped"], rule=others[0]["id"])
    assert by_id(paired_client)[others[0]["id"]]["last_run"] is None


def test_toggle_and_put_responses_include_last_run(paired_client, conn):
    seed_statuses(conn, ["ok"], rule="ejemplo-buenos-dias")
    r = paired_client.post("/api/v1/rules/ejemplo-buenos-dias/toggle")
    assert r.json()["rule"]["last_run"]["id"] == 1
    created = put(paired_client, "manana", sched_rule())
    assert created.json()["rule"]["last_run"] is None
    seed_statuses(conn, ["running"], rule="manana")
    again = put(paired_client, "manana", sched_rule())
    assert again.json()["rule"]["last_run"]["status"] == "running"


def test_busy_pool_after_the_write_returns_last_run_null(paired_client, conn, monkeypatch):
    import contextlib

    from app import db
    from app.api import rules as rules_api

    @contextlib.asynccontextmanager
    async def busy(app):
        raise db.PoolTimeoutError("busy")
        yield

    monkeypatch.setattr(rules_api, "db_slot", busy)
    r = paired_client.post("/api/v1/rules/ejemplo-buenos-dias/toggle")
    assert r.status_code == 200 and r.json()["rule"]["last_run"] is None
    r = put(paired_client, "manana", sched_rule())
    assert r.status_code == 201 and r.json()["rule"]["last_run"] is None


def test_put_and_toggle_borrow_through_the_db_slot(app, paired_client, monkeypatch):
    import contextlib

    from app.api import rules as rules_api

    entered = []
    real = rules_api.db_slot

    @contextlib.asynccontextmanager
    async def spy(a):
        entered.append(1)
        async with real(a):
            yield

    monkeypatch.setattr(rules_api, "db_slot", spy)
    paired_client.post("/api/v1/rules/ejemplo-buenos-dias/toggle")
    put(paired_client, "manana", sched_rule())
    assert len(entered) == 2


def test_listing_rules_reads_last_runs_with_one_query(app, paired_client, conn):
    for i in range(5):
        put(paired_client, f"extra{i}", sched_rule(f"extra{i}"))
        seed_statuses(conn, ["ok"], rule=f"extra{i}")
    statements: list[str] = []
    for c in app.state.pool._all:
        c.set_trace_callback(statements.append)
    try:
        assert paired_client.get("/api/v1/rules").status_code == 200
    finally:
        for c in app.state.pool._all:
            c.set_trace_callback(None)
    assert len([q for q in statements if "rule_runs" in q]) == 1


# --- end to end ---------------------------------------------------------------------------------------


@respx.mock
def test_put_scheduled_rule_fire_job_ntfy_and_run_visible(app, paired_client):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "abc"}))
    text = (
        'id: aviso\ndry_run: false\nwhen:\n  schedule:\n    cron: "0 3 1 1 *"\n'
        "then:\n  - notify: {title: \"Hola {{ now.strftime('%H:%M') }}\"}\n"
    )
    assert put(paired_client, "aviso", text).status_code == 201
    fut = asyncio.run_coroutine_threadsafe(
        app.state.scheduler.fire_rule("aviso", DEFAULT_NOW), app.state.loop
    )
    fut.result(5)
    # The run row is visible while still "running": wait for it to finish.
    assert until(
        lambda: [r["status"] for r in paired_client.get("/api/v1/runs?rule=aviso").json()["runs"]] == ["ok"],
        5.0,
    )
    (run,) = paired_client.get("/api/v1/runs?rule=aviso").json()["runs"]
    assert run["status"] == "ok" and run["dry_run"] is False
    assert run["event"]["type"] == "schedule" and run["event"]["data"]["rule_id"] == "aviso"
    assert route.called
    assert json.loads(route.calls.last.request.content)["title"].startswith("Hola ")


def test_put_rule_id_precheck_runs_off_the_event_loop(paired_client, monkeypatch):
    on_loop: list[bool] = []
    real = rules_api._declared_id

    def spy(text):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return real(text)

    monkeypatch.setattr(rules_api, "_declared_id", spy)
    text = 'id: other\nwhen: {schedule: {cron: "0 8 * * *"}}\nthen:\n  - notify: {title: a, body: b}\n'
    r = paired_client.put("/api/v1/rules/mine", content=text, headers={"Content-Type": "text/yaml"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_ID_MISMATCH"
    assert on_loop == [False]
