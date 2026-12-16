"""Runner: rule_events / rule_runs rows, dry run, interrupted runs, timeouts, condition errors, plugins."""

from __future__ import annotations

import asyncio
import json
import logging
import time

import httpx
import pytest
import respx

from app.api.deps import db_slot
from app.rules import conditions
from app.rules.runner import INTERRUPTED, insert_rule_event, insert_rule_run, mark_interrupted_runs
from tests.conftest import FakeClock
from tests.rules_helpers import registry_with_actions
from tests.rules_runtime import build_app, ev, handle, rule_text, runs

NTFY = "http://127.0.0.1:8002"


def test_event_matching_three_rules_writes_one_event_and_three_runs(settings, clock, conn):
    files = {r: rule_text(r) for r in ("a", "b", "c")}
    app = build_app(settings, clock, files)
    handle(app, ev(subject="hola"))
    events = conn.execute("SELECT * FROM rule_events").fetchall()
    assert len(events) == 1
    assert json.loads(events[0]["event"])["data"] == {"subject": "hola"}
    rows = runs(conn)
    assert [r["rule"] for r in rows] == ["a", "b", "c"]
    assert {r["event_id"] for r in rows} == {events[0]["id"]}
    assert all(r["status"] == "ok" for r in rows)
    assert rows[0]["result"]["actions"] == [
        {"action": "test.record", "params": {"x": "hola"}, "status": "ok", "detail": {}}
    ]


def test_event_matching_no_rule_writes_nothing(settings, clock, conn):
    app = build_app(settings, clock, {"a": rule_text("a")})
    handle(app, ev("other.thing"))
    assert conn.execute("SELECT COUNT(*) FROM rule_events").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rule_runs").fetchone()[0] == 0


def test_skipped_and_no_match_rows(settings, clock, conn):
    files = {
        "top": rule_text("top", extra="priority: 10\nstop: true\n", if_="{subject: {contains_any: [yes]}}"),
        "low": rule_text("low"),
    }
    app = build_app(settings, clock, files)
    handle(app, ev(subject="nope"))
    handle(app, ev(subject="yes"))
    rows = runs(conn)
    assert [(r["rule"], r["status"], r["skipped_by"]) for r in rows] == [
        ("top", "no_match", None),
        ("low", "ok", None),
        ("top", "ok", None),
        ("low", "skipped", "top"),
    ]


def test_late_flag_comes_from_event_data(settings, clock, conn):
    app = build_app(settings, clock, {"a": rule_text("a", when="late.test")})
    handle(app, ev("late.test", late=True, subject="x"))
    assert runs(conn)[0]["late"] == 1


def test_dry_run_renders_but_runs_nothing(settings, clock, conn, caplog):
    called = []
    reg = registry_with_actions()

    async def spy(params, actx):
        called.append(params)
        return {}

    reg.register_action("test.spy", lambda p: None, spy)
    files = {
        "d": rule_text("d", then='- test.spy: {x: "{{ subject }}"}', extra="dry_run: true\nstop: true\n")
    }
    app = build_app(settings, clock, files, reg)
    with caplog.at_level(logging.INFO):
        handle(app, ev(subject="hola"))
    assert called == []
    (row,) = runs(conn)
    assert (row["status"], row["dry_run"]) == ("dry_run", 1)
    assert row["result"] == {
        "actions": [{"action": "test.spy", "params": {"x": "hola"}, "status": "would_run"}],
        "would_stop": True,
    }
    assert "dry run rule=d would run test.spy" in caplog.text


def test_dry_run_template_error_is_reported(settings, clock, conn):
    files = {"d": rule_text("d", then='- test.record: {x: "{{ missing }}"}', extra="dry_run: true\n")}
    app = build_app(settings, clock, files)
    handle(app, ev(subject="hola"))
    (row,) = runs(conn)
    assert row["status"] == "error" and "template error: 'missing' is undefined" in row["error"]


def test_failing_action_does_not_stop_the_next_one(settings, clock, conn):
    reg = registry_with_actions()

    async def boom(params, actx):
        raise RuntimeError("secret detail")

    reg.register_action("test.boom", lambda p: None, boom)
    then = "- test.boom: {}\n  - test.record: {}"
    app = build_app(settings, clock, {"r": rule_text("r", then=then)}, reg)
    handle(app, ev())
    (row,) = runs(conn)
    assert row["status"] == "error"
    assert row["error"] == "test.boom: unexpected error: RuntimeError"
    assert [a["status"] for a in row["result"]["actions"]] == ["error", "ok"]
    assert "secret detail" not in json.dumps(row["result"])


def test_template_error_fails_that_action_only(settings, clock, conn):
    then = '- test.record: {x: "{{ nope }}"}\n  - test.record: {}'
    app = build_app(settings, clock, {"r": rule_text("r", then=then)})
    handle(app, ev())
    (row,) = runs(conn)
    assert row["result"]["actions"][0]["error"] == "template error: 'nope' is undefined"
    assert row["result"]["actions"][1]["status"] == "ok"


def test_action_timeouts_are_recorded(settings, clock, conn):
    reg = registry_with_actions()

    async def slow(params, actx):
        await asyncio.sleep(5)

    async def raises_timeout(params, actx):
        raise TimeoutError

    reg.register_action("test.slow", lambda p: None, slow, timeout_s=0.1)
    reg.register_action("test.default", lambda p: None, raises_timeout)  # default timeout_s is 10
    then = "- test.slow: {}\n  - test.default: {}"
    app = build_app(settings, clock, {"r": rule_text("r", then=then)}, reg)
    started = time.monotonic()
    handle(app, ev())
    assert time.monotonic() - started < 3
    (row,) = runs(conn)
    assert [a["error"] for a in row["result"]["actions"]] == [
        "timeout after 0.1s",
        "unexpected error: TimeoutError",  # raised by the executor itself, not by our deadline
    ]
    assert row["status"] == "error"


def test_killed_between_actions_leaves_running_row_and_startup_marks_it(settings, clock, conn, app):
    reg = registry_with_actions()
    gate = asyncio.Event()

    async def hang(params, actx):
        await gate.wait()
        return {}

    reg.register_action("test.hang", lambda p: None, hang, timeout_s=60)
    then = "- test.record: {x: 1}\n  - test.hang: {}"
    app = build_app(settings, clock, {"r": rule_text("r", then=then)}, reg)

    async def scenario():
        task = asyncio.create_task(app.state.runner.handle_event(ev()))
        for _ in range(200):
            await asyncio.sleep(0.01)
            rows = runs(conn)
            if rows and rows[0]["result"]["actions"]:
                break
        task.cancel()  # "kill" the process between the actions
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    (row,) = runs(conn)
    assert row["status"] == "running"
    assert [a["action"] for a in row["result"]["actions"]] == ["test.record"]

    assert mark_interrupted_runs(conn) == 1
    (row,) = runs(conn)
    assert (row["status"], row["error"]) == ("error", INTERRUPTED)
    assert [a["action"] for a in row["result"]["actions"]] == ["test.record"]


def test_catastrophic_regex_is_a_condition_error_with_one_warning(settings, clock, conn, caplog):
    files = {"r": rule_text("r", if_="{subject: {matches: '^(a|aa)+$'}}")}
    app = build_app(settings, clock, files)
    started = time.monotonic()
    with caplog.at_level(logging.WARNING):
        handle(app, ev(subject="a" * 40 + "!"))
    assert time.monotonic() - started < 1
    (row,) = runs(conn)
    assert row["status"] == "error"
    assert row["error"] == "condition error: regex timeout (50 ms) on subject"
    assert [r.getMessage() for r in caplog.records if "regex timeout" in r.getMessage()] == [
        "regex timeout rule=r field=subject"
    ]


def test_predicate_value_error_is_a_condition_error_without_timeout_warning(settings, clock, conn, caplog):
    reg = registry_with_actions()

    def compile_bad(arg):
        def predicate(value, ctx):
            raise ValueError("x")

        return predicate

    reg.register_condition("bad", compile_bad)
    files = {"r": rule_text("r", if_="{subject: {bad: 1}}")}
    app = build_app(settings, clock, files, reg)
    with caplog.at_level(logging.WARNING):
        handle(app, ev(subject="s"))
    (row,) = runs(conn)
    assert (row["status"], row["error"]) == ("error", "condition error: x")
    assert "regex timeout" not in caplog.text


def test_matches_timeout_releases_the_gil_so_health_answers(settings, clock, monkeypatch):
    """With MATCH_TIMEOUT_S patched to 1 s, GET /api/health still answers fast while the match runs."""
    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.conftest import LOGIN

    monkeypatch.setattr(conditions, "MATCH_TIMEOUT_S", 1.0)
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    (settings.rules_dir / "r.yml").write_text(
        rule_text("r", if_="{subject: {matches: '^(a|aa)+$'}}"), encoding="utf-8"
    )
    app = create_app(settings, clock, registry_with_actions())
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        c.portal.call(app.state.bus.publish, ev(subject="a" * 40 + "!"))
        time.sleep(0.2)  # the worker thread is inside the match
        t0 = time.monotonic()
        r = c.get("/api/health")
        elapsed = time.monotonic() - t0
        assert r.status_code == 200
        assert elapsed < 0.2
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:  # and the run is eventually recorded as a condition error
            with app.state.pool.connection() as conn:
                row = conn.execute("SELECT status, error FROM rule_runs").fetchone()
            if row:
                break
            time.sleep(0.05)
        assert row["status"] == "error" and "regex timeout (1000 ms)" in row["error"]


# --- section 2: plugins end to end through the runner ---------------------------------------------


def _plugin_registry(provider):
    reg = registry_with_actions()
    reg.register_trigger(
        "test.ping",
        validate=lambda p: {"n": int(p["n"])},
        match=lambda ev_, params, rid: ev_.type == "test.ping" and ev_.data.get("n") == params["n"],
    )
    reg.register_condition("equals", lambda arg: lambda value, c: value == arg)
    reg.register_condition_key("flag", lambda arg: lambda c: c.extras.get("flag") == arg)
    reg.register_context("flag", provider)
    return reg


PING_RULE = """\
id: ping
when:
  test.ping: {n: 3}
if:
  all:
    - who: {equals: ana}
    - flag: true
then:
  - test.record: {who: "{{ who }}"}
"""


def test_fake_trigger_operator_flag_and_action_run_end_to_end(settings, clock, conn):
    async def provider(now):
        return True

    app = build_app(settings, clock, {"ping": PING_RULE}, _plugin_registry(provider))
    assert app.state.rules.current.errors == ()
    handle(app, ev("test.ping", n=4, who="ana"))  # trigger params do not match: no rows
    assert runs(conn) == []
    handle(app, ev("test.ping", n=3, who="ana"))
    handle(app, ev("test.ping", n=3, who="bob"))
    assert [(r["status"]) for r in runs(conn)] == ["ok", "no_match"]
    assert runs(conn)[0]["result"]["actions"][0]["params"] == {"who": "ana"}


@pytest.mark.parametrize("failure", ["raise", "timeout"])
def test_failing_context_provider_yields_none_and_a_warning(
    settings, clock, conn, caplog, monkeypatch, failure
):
    from app.rules import runner

    monkeypatch.setattr(runner, "PROVIDER_TIMEOUT_S", 0.05)

    async def provider(now):
        if failure == "raise":
            raise RuntimeError("provider down")
        await asyncio.sleep(5)

    app = build_app(settings, clock, {"ping": PING_RULE}, _plugin_registry(provider))
    with caplog.at_level(logging.WARNING):
        handle(app, ev("test.ping", n=3, who="ana"))
    assert [r["status"] for r in runs(conn)] == ["no_match"]  # `flag: true` is false with None
    assert any(
        r.levelno == logging.WARNING and "context provider flag failed" in r.getMessage()
        for r in caplog.records
    )


def test_lists_are_loaded_casefolded_for_in_list(settings, clock, conn):
    conn.execute("INSERT INTO lists (name, value) VALUES ('vip', 'Ana@Example.com')")
    files = {"v": rule_text("v", then="- test.record: {}", if_="{from: {in_list: vip}}")}
    app = build_app(settings, clock, files)
    handle(app, ev(**{"from": "ana@example.com"}))
    handle(app, ev(**{"from": "x@example.com"}))
    assert [r["status"] for r in runs(conn)] == ["ok", "no_match"]


def test_row_helpers_are_reusable_by_the_scheduler(settings, clock, conn):
    event_id = insert_rule_event(conn, ev("schedule", rule_id="r"), clock())
    insert_rule_run(
        conn, rule="r", event_id=event_id, status="error", ts=clock(), error="dropped: event queue full"
    )
    assert runs(conn)[0]["error"] == "dropped: event queue full"


def test_clock_fixture_is_the_injected_one(settings, clock):
    app = build_app(settings, clock, {})
    assert isinstance(app.state.clock, FakeClock)
    assert httpx  # imported for respx users in test_rules_actions
    assert respx


def test_non_json_action_detail_is_stringified_and_does_not_break_the_run(settings, clock, conn):
    import datetime as dt

    reg = registry_with_actions()

    async def odd(params, actx):
        return {"when": dt.datetime(2026, 1, 2, tzinfo=dt.UTC), "tags": {1}}

    async def bad(params, actx):
        return {"x": float("nan"), 1: object()}  # a key json.dumps accepts, a value default=str handles

    reg.register_action("test.odd", lambda p: None, odd)
    reg.register_action("test.bad", lambda p: None, bad)
    then = "- test.odd: {}\n  - test.bad: {}\n  - test.record: {}"
    app = build_app(settings, clock, {"r": rule_text("r", then=then)}, reg)
    handle(app, ev())
    (row,) = runs(conn)
    assert row["status"] != "running"
    statuses = [a["status"] for a in row["result"]["actions"]]
    assert statuses[0] == "ok" and statuses[-1] == "ok"
    assert isinstance(row["result"]["actions"][0]["detail"]["when"], str)


def test_unserialisable_detail_is_an_action_error(settings, clock, conn):
    reg = registry_with_actions()

    async def circular(params, actx):
        d = {}
        d["self"] = d
        return d

    reg.register_action("test.circular", lambda p: None, circular)
    then = "- test.circular: {}\n  - test.record: {}"
    app = build_app(settings, clock, {"r": rule_text("r", then=then)}, reg)
    handle(app, ev())
    (row,) = runs(conn)
    assert row["status"] == "error"
    assert [a["status"] for a in row["result"]["actions"]] == ["error", "ok"]
    assert "detail" in row["result"]["actions"][0]["error"]


def test_a_failing_outcome_does_not_stop_the_other_rules(settings, clock, conn, monkeypatch, caplog):
    app = build_app(settings, clock, {"a": rule_text("a"), "b": rule_text("b")})
    runner = app.state.runner
    real = runner._live_run

    async def flaky(outcome, *args):
        if outcome.rule.id == "a":
            raise RuntimeError("db exploded")
        return await real(outcome, *args)

    monkeypatch.setattr(runner, "_live_run", flaky)
    handle(app, ev(subject="x"))
    assert [(r["rule"], r["status"]) for r in runs(conn)] == [("b", "ok")]
    assert "db exploded" in caplog.text


def test_event_with_no_matching_enabled_rule_skips_context_and_db(settings, clock, conn, monkeypatch):
    app = build_app(settings, clock, {"a": rule_text("a", extra="enabled: false\n")})
    runner = app.state.runner

    async def boom(now):
        raise AssertionError("context must not be evaluated")

    monkeypatch.setattr(runner, "_eval_context", boom)
    handle(app, ev())
    handle(app, ev("other.thing"))
    assert conn.execute("SELECT COUNT(*) FROM rule_events").fetchone()[0] == 0


# --- ActionContext services (specs/email-triage/prd.md "Core-platform changes" 1) ---------------------


def test_action_context_keeps_working_with_the_original_seven_fields():
    from app.rules.registry import ActionContext

    ctx = ActionContext(None, None, None, None, None, None, None)
    assert (ctx.pool, ctx.db_slot) == (None, None)
    assert ctx.services == {}


def test_runner_passes_pool_db_slot_and_services_to_actions(settings, clock, conn):
    seen = {}

    async def execute(params, actx):
        seen["pool"], seen["services"] = actx.pool, actx.services
        async with actx.db_slot():
            with actx.pool.connection() as c:
                seen["row"] = c.execute("SELECT 41 + 1").fetchone()[0]
        return {}

    reg = registry_with_actions()
    reg.register_action("test.db", lambda p: None, execute)
    app = build_app(settings, clock, {"dbrule": rule_text("dbrule", then="- test.db: {}")}, reg)
    assert app.state.rules.current.errors == ()
    app.state.services["thing"] = object()
    handle(app, ev("email.received"))
    assert [r["status"] for r in runs(conn)] == ["ok"]
    assert seen["pool"] is app.state.pool
    assert seen["services"] is app.state.services
    assert seen["services"]["thing"] is app.state.services["thing"]
    assert seen["row"] == 42


def test_app_state_services_starts_with_context_and_changes_only(app):
    assert set(app.state.services) == {"context", "changes"}  # the others are created by the lifespan


# --- phone context (prd2 section 1.2) ----------------------------------------------------------------


@pytest.mark.parametrize("dry", [True, False])
def test_template_renders_the_current_mode(settings, clock, conn, dry):
    text = rule_text(
        "modo", then='- test.record: {m: "{{ context.mode }}"}', extra=f"dry_run: {dry}\n".lower()
    )
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    (settings.rules_dir / "context.yml").write_text("modes:\n  casa: {}\n", encoding="utf-8")
    app = build_app(settings, clock, {"modo": text})
    app.state.context_file.reload()
    asyncio.run(
        app.state.services["context"].set_mode(
            "casa", manual=True, until=None, origin="test", device_id=None, db_slot=lambda: db_slot(app)
        )
    )
    handle(app, ev())
    (run,) = runs(conn)
    assert run["result"]["actions"][0]["params"] == {"m": "casa"}


def test_context_template_without_mode_renders_none(settings, clock, conn):
    text = rule_text("modo", then='- test.record: {m: "{{ context.mode }}"}')
    app = build_app(settings, clock, {"modo": text})
    handle(app, ev())
    (run,) = runs(conn)
    assert run["result"]["actions"][0]["params"] == {"m": "None"}


@respx.mock
def test_a_suppressed_notify_marks_the_run_entry(settings, clock, conn):
    route = respx.post("http://127.0.0.1:8002").mock(return_value=httpx.Response(200, json={"id": "x"}))
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    (settings.rules_dir / "context.yml").write_text(
        "modes:\n  no-molestar: {min_priority: high}\n", encoding="utf-8"
    )
    app = build_app(settings, clock, {"r": rule_text("r", then="- notify: {title: hola}")})
    app.state.context_file.reload()
    asyncio.run(
        app.state.services["context"].set_mode(
            "no-molestar", manual=True, until=None, origin="t", device_id=None, db_slot=lambda: db_slot(app)
        )
    )
    handle(app, ev())
    (run,) = runs(conn)
    (entry,) = run["result"]["actions"]
    assert not route.called
    assert run["status"] == "ok"
    assert entry["suppressed"] is True and entry["suppressed_mode"] == "no-molestar"
    assert entry["detail"] == {"ntfy_id": None}


@respx.mock
def test_a_pushed_notify_has_no_suppressed_marker(settings, clock, conn):
    respx.post("http://127.0.0.1:8002").mock(return_value=httpx.Response(200, json={"id": "x"}))
    app = build_app(settings, clock, {"r": rule_text("r", then="- notify: {title: hola}")})
    handle(app, ev())
    (run,) = runs(conn)
    assert "suppressed" not in run["result"]["actions"][0]


@respx.mock
def test_execute_action_marks_a_suppressed_notify(settings, clock):
    from app.notifier import record_notifications  # noqa: F401
    from app.rules.model import ActionCall  # noqa: F401
    from app.rules.runner import execute_action

    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    (settings.rules_dir / "context.yml").write_text(
        "modes:\n  no-molestar: {min_priority: high}\n", encoding="utf-8"
    )
    app = build_app(settings, clock, {"r": rule_text("r", then="- notify: {title: hola}")})
    app.state.context_file.reload()
    app.state.rules.reload()
    rule = app.state.rules.current.rules[0]
    state = app.state
    from app.rules.registry import ActionContext
    from app.rules.templates import build_context

    async def go():
        await state.services["context"].set_mode(
            "no-molestar", manual=True, until=None, origin="t", device_id=None, db_slot=lambda: db_slot(app)
        )
        actx = ActionContext(
            event=ev(),
            rule=rule,
            now=clock(),
            settings=state.settings,
            notifier=state.notifier,
            http=state.ntfy_http,
            rule_writer=state.rules,
        )
        return await execute_action(
            app.state.registry, rule.then[0], build_context(ev(), rule, clock(), {}), actx
        )

    entry = asyncio.run(go())
    assert not route.called
    assert entry["status"] == "ok"
    assert entry["suppressed"] is True and entry["suppressed_mode"] == "no-molestar"
