"""RuleStore: isolation, idempotent reload, atomic writes, ruamel edits, seeding, watcher, thread guard."""

from __future__ import annotations

import asyncio
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.rules import loader
from app.rules.loader import RuleNotFound, RuleStore
from app.rules.model import RuleError
from app.rules.registry import default_registry
from tests.conftest import LOGIN
from tests.rules_helpers import EXAMPLE_IDS, registry_with_actions
from tests.rules_runtime import build_app, ev, handle, rule_text

COMMENTED = """\
# Header comment
id: commented   # trailing comment
description: Has comments
when: email.received
# before the actions
then:
  - test.record: {x: 1}   # inline
# footer
"""


class Changes(list):
    def __call__(self, ruleset):
        self.append(ruleset)


@pytest.fixture
def rules_dir(tmp_path):
    d = tmp_path / "rules"
    d.mkdir()
    return d


def make_store(rules_dir, **kw):
    changes = Changes()
    store = RuleStore(
        rules_dir,
        registry_with_actions(),
        changes,
        example_dir=kw.pop("example_dir", None) or rules_dir / "_none",
        **kw,
    )
    return store, changes


def put(rules_dir, name, text):
    (rules_dir / f"{name}.yml").write_bytes(text.encode("utf-8"))


def test_invalid_files_are_isolated_and_reported(rules_dir, caplog):
    put(rules_dir, "good", rule_text("good"))
    put(rules_dir, "bad", "id: bad\nwhen: x.y\nthen: nope\n")
    put(rules_dir, "broken", "id: [unclosed\n")
    put(rules_dir, "mismatch", rule_text("other-id"))
    store, changes = make_store(rules_dir)
    assert store.reload() is True
    cur = store.current
    assert [r.id for r in cur.rules] == ["good"]
    errors = {e.file: e for e in cur.errors}
    assert set(errors) == {"bad.yml", "broken.yml", "mismatch.yml"}
    assert errors["mismatch.yml"].error == "id 'other-id' does not match file name 'mismatch.yml'"
    assert errors["bad.yml"].line is not None and errors["bad.yml"].source.startswith("id: bad")
    assert "invalid rule file=bad.yml" in caplog.text
    assert cur.sources == {"good": rule_text("good")}
    assert len(changes) == 1


def test_reload_is_idempotent_and_detects_changes(rules_dir):
    put(rules_dir, "a", rule_text("a"))
    store, changes = make_store(rules_dir)
    assert store.reload() is True
    assert store.reload() is False
    assert len(changes) == 1
    first = store.current.rules[0]
    put(rules_dir, "a", rule_text("a", extra="priority: 5\n"))
    assert store.reload() is True and store.current.rules[0].priority == 5
    assert store.current.rules[0].source_hash != first.source_hash
    put(rules_dir, "b", rule_text("b"))
    assert store.reload() is True
    (rules_dir / "a.yml").unlink()
    assert store.reload() is True and [r.id for r in store.current.rules] == ["b"]
    assert len(changes) == 4


def test_unchanged_files_are_not_reparsed(rules_dir, monkeypatch):
    put(rules_dir, "a", rule_text("a"))
    store, _ = make_store(rules_dir)
    store.reload()
    calls = []
    real = loader.parse_rule
    monkeypatch.setattr(loader, "parse_rule", lambda *a: calls.append(a[1]) or real(*a))
    put(rules_dir, "b", rule_text("b"))
    store.reload()
    assert calls == ["b.yml"]


def test_non_rule_files_and_dotfiles_are_ignored(rules_dir):
    put(rules_dir, "a", rule_text("a"))
    (rules_dir / ".a.yml.abc.tmp").write_text("junk")
    (rules_dir / "notes.txt").write_text("junk")
    (rules_dir / ".hidden.yml").write_text("junk")
    store, _ = make_store(rules_dir)
    store.reload()
    assert [r.id for r in store.current.rules] == ["a"] and store.current.errors == ()


def test_a_failing_on_change_does_not_break_the_store(rules_dir):
    put(rules_dir, "a", rule_text("a"))

    def boom(_):
        raise RuntimeError("x")

    store = RuleStore(rules_dir, registry_with_actions(), boom)
    assert store.reload() is True and len(store.current.rules) == 1


# --- writes ----------------------------------------------------------------------------------------


def test_write_rule_writes_text_exactly_and_reports_created(rules_dir):
    store, changes = make_store(rules_dir)
    rule, created = store.write_rule("commented", COMMENTED)
    assert created is True and rule.id == "commented"
    assert (rules_dir / "commented.yml").read_bytes() == COMMENTED.encode()
    assert store.current.rules[0].id == "commented" and len(changes) == 1
    _, created = store.write_rule("commented", COMMENTED.replace("Has comments", "Edited"))
    assert created is False
    assert store.current.rules[0].description == "Edited"
    assert list(rules_dir.glob(".*tmp")) == []


def test_write_rule_rejects_invalid_text_and_leaves_the_file_alone(rules_dir):
    store, changes = make_store(rules_dir)
    store.write_rule("a", rule_text("a"))
    before = (rules_dir / "a.yml").read_bytes()
    with pytest.raises(RuleError):
        store.write_rule("a", "id: a\nwhen: x.y\nthen: []\n")
    with pytest.raises(RuleError, match="does not match file name"):
        store.write_rule("a", rule_text("b"))
    with pytest.raises(RuleError):
        store.write_rule("../evil", rule_text("evil"))
    assert (rules_dir / "a.yml").read_bytes() == before
    assert sorted(p.name for p in rules_dir.iterdir()) == ["a.yml"]
    assert len(changes) == 1


def test_a_crash_between_temp_write_and_rename_leaves_the_old_file(rules_dir, monkeypatch):
    store, _ = make_store(rules_dir)
    store.write_rule("a", rule_text("a"))
    old = (rules_dir / "a.yml").read_bytes()

    def crash(*_):
        raise OSError("power cut")

    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(OSError):
        store.write_rule("a", rule_text("a", extra="priority: 9\n"))
    monkeypatch.undo()
    assert (rules_dir / "a.yml").read_bytes() == old
    assert list(rules_dir.glob(".*tmp")) == []


def test_stale_tmp_files_are_deleted_at_startup(rules_dir):
    stale = rules_dir / ".a.yml.deadbeef.tmp"
    stale.write_text("half written")
    put(rules_dir, "a", rule_text("a"))
    store, _ = make_store(rules_dir)
    store.start()
    assert not stale.exists() and [r.id for r in store.current.rules] == ["a"]


def test_atomic_write_survives_a_failing_directory_fsync(rules_dir, monkeypatch):
    monkeypatch.setattr(loader.os, "name", "posix")
    monkeypatch.setattr(loader.os, "open", lambda *a, **k: (_ for _ in ()).throw(OSError("no dir fsync")))
    path = rules_dir / "x.yml"
    loader.atomic_write(path, b"data")
    assert path.read_bytes() == b"data"


# --- set_enabled -----------------------------------------------------------------------------------


def test_set_enabled_keeps_every_comment_and_inserts_after_description(rules_dir):
    store, _ = make_store(rules_dir)
    store.write_rule("commented", COMMENTED)
    rule = store.set_enabled("commented", False)
    assert rule.enabled is False
    text = (rules_dir / "commented.yml").read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines.index("description: Has comments") + 1 == lines.index("enabled: false")
    expected = COMMENTED.replace("description: Has comments\n", "description: Has comments\nenabled: false\n")
    assert text == expected  # every other line, comment or not, byte-identical
    assert store.current.rules[0].enabled is False


def test_set_enabled_follows_the_file_indentation_and_line_endings(rules_dir):
    flat = "id: flat\nwhen: x.y\nthen:\n- test.record: {x: 1}  # c\n"
    crlf = flat.replace("\n", "\r\n")
    store, _ = make_store(rules_dir)
    for name, text in (("flat", flat), ("crlf", crlf.replace("flat", "crlf"))):
        put(rules_dir, name, text.replace("id: flat", f"id: {name}"))
    store.reload()
    for name in ("flat", "crlf"):
        store.set_enabled(name, False)
        got = (rules_dir / f"{name}.yml").read_bytes().decode()
        assert "enabled: false" in got and "- test.record: {x: 1}  # c" in got
    assert "\r\n" in (rules_dir / "crlf.yml").read_bytes().decode()
    assert "\r\n" not in (rules_dir / "flat.yml").read_bytes().decode()


def test_set_enabled_inserts_after_id_without_description(rules_dir):
    store, _ = make_store(rules_dir)
    store.write_rule("a", rule_text("a"))
    store.set_enabled("a", False)
    assert (rules_dir / "a.yml").read_text().splitlines()[:2] == ["id: a", "enabled: false"]


def test_set_enabled_twice_returns_to_the_original_bytes(rules_dir):
    text = COMMENTED.replace("description: Has comments\n", "description: Has comments\nenabled: true\n")
    store, _ = make_store(rules_dir)
    store.write_rule("commented", text)
    store.set_enabled("commented", False)
    assert b"enabled: false" in (rules_dir / "commented.yml").read_bytes()
    store.set_enabled("commented", True)
    assert (rules_dir / "commented.yml").read_bytes() == text.encode()


def test_set_enabled_without_change_writes_nothing(rules_dir):
    store, changes = make_store(rules_dir)
    store.write_rule("a", rule_text("a"))
    mtime = (rules_dir / "a.yml").stat().st_mtime_ns
    store.set_enabled("a", True)
    assert (rules_dir / "a.yml").stat().st_mtime_ns == mtime and len(changes) == 1


def test_set_enabled_unknown_or_invalid_rule(rules_dir):
    put(rules_dir, "bad", "id: bad\n")
    store, _ = make_store(rules_dir)
    store.reload()
    for rid in ("bad", "missing"):
        with pytest.raises(RuleNotFound):
            store.set_enabled(rid, False)


# --- seeding ---------------------------------------------------------------------------------------


def test_empty_dir_is_seeded_from_rules_example(tmp_path):
    rules = tmp_path / "rules"
    example = tmp_path / "example"
    example.mkdir()
    (example / "uno.yml").write_text(rule_text("uno"))
    store = RuleStore(rules, registry_with_actions(), Changes(), example_dir=example)
    store.start()
    assert [r.id for r in store.current.rules] == ["uno"]


def test_non_empty_dir_is_not_seeded_and_files_are_never_overwritten(tmp_path):
    rules = tmp_path / "rules"
    rules.mkdir()
    example = tmp_path / "example"
    example.mkdir()
    (example / "uno.yml").write_text(rule_text("uno"))
    (example / "dos.yml").write_text(rule_text("dos"))
    (rules / "mine.yml").write_text(rule_text("mine"))
    store = RuleStore(rules, registry_with_actions(), Changes(), example_dir=example)
    store.start()
    assert [r.id for r in store.current.rules] == ["mine"]
    (rules / "mine.yml").unlink()
    (example / "mine.yml").write_text("mine: overwritten")
    store._seed()  # dir is empty again: seeds, but would not overwrite an existing file
    assert (rules / "mine.yml").read_text() == "mine: overwritten"


def test_the_repo_example_rules_are_valid_and_seeded_by_default(tmp_path):
    store = RuleStore(tmp_path / "rules", default_registry(), Changes())
    store.start()
    assert store.current.errors == ()
    assert sorted(r.id for r in store.current.rules) == EXAMPLE_IDS
    assert all(r.dry_run and r.enabled for r in store.current.rules)
    rule = next(r for r in store.current.rules if r.id == "ejemplo-buenos-dias")
    assert rule.when.params == {"cron": "0 8 * * mon-fri", "timezone": "Europe/Madrid"}


# --- thread affinity -------------------------------------------------------------------------------


def test_store_methods_raise_on_the_event_loop_thread(rules_dir):
    store, _ = make_store(rules_dir)
    store.write_rule("a", rule_text("a"))

    async def on_loop():
        for call in (
            store.reload,
            store.start,
            lambda: store.write_rule("b", rule_text("b")),
            lambda: store.set_enabled("a", False),
        ):
            with pytest.raises(RuntimeError, match="event loop thread"):
                call()
        await asyncio.to_thread(store.reload)  # fine off the loop

    asyncio.run(on_loop())


# --- watcher ---------------------------------------------------------------------------------------


async def _until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return predicate()


def test_real_watcher_picks_up_external_saves_within_two_seconds(rules_dir):
    store, changes = make_store(rules_dir, debounce_ms=50)

    async def scenario():
        await asyncio.to_thread(store.start)
        base = len(changes)
        task = asyncio.create_task(store.watch())
        await asyncio.sleep(0.3)  # watcher armed
        put(rules_dir, "new", rule_text("new"))
        assert await _until(lambda: [r.id for r in store.current.rules] == ["new"], 2.0)
        put(rules_dir, "broken", "id: [x\n")  # invalid: reported, the valid rule keeps working
        assert await _until(lambda: [e.file for e in store.current.errors] == ["broken.yml"], 2.0)
        assert [r.id for r in store.current.rules] == ["new"]
        assert len(changes) == base + 2
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_write_rule_followed_by_the_watcher_event_is_exactly_one_change(rules_dir):
    store, changes = make_store(rules_dir, debounce_ms=50)

    async def scenario():
        await asyncio.to_thread(store.start)
        base = len(changes)
        task = asyncio.create_task(store.watch())
        await asyncio.sleep(0.3)
        await asyncio.to_thread(store.write_rule, "a", rule_text("a"))
        await asyncio.sleep(1.0)  # the watcher fires and rescans: identical hashes
        assert len(changes) == base + 1
        await asyncio.to_thread(store.set_enabled, "a", False)
        await asyncio.sleep(1.0)
        assert len(changes) == base + 2
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_watch_survives_awatch_failures_and_keeps_reloading(rules_dir, monkeypatch, caplog):
    import watchfiles

    store, _ = make_store(rules_dir, debounce_ms=50)
    monkeypatch.setattr(loader, "WATCH_RETRY_S", 0.05)
    real = watchfiles.awatch
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("inotify watch limit reached")
        return real(*args, **kwargs)

    monkeypatch.setattr(watchfiles, "awatch", flaky)

    async def scenario():
        await asyncio.to_thread(store.start)
        task = asyncio.create_task(store.watch())
        assert await _until(lambda: len(calls) >= 2, 3.0)
        await asyncio.sleep(0.3)
        assert not task.done()
        put(rules_dir, "late", rule_text("late"))
        assert await _until(lambda: [r.id for r in store.current.rules] == ["late"], 3.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert "rules watcher failed" in caplog.text


def test_set_enabled_sees_an_edit_inside_the_debounce_window(rules_dir):
    put(rules_dir, "a", rule_text("a"))
    store, _ = make_store(rules_dir)
    store.reload()
    put(rules_dir, "a", "id: [broken\n")  # edited, watcher has not reloaded yet
    with pytest.raises(RuleNotFound):
        store.set_enabled("a", False)


def test_set_enabled_converts_yaml_errors_to_rule_errors(rules_dir, monkeypatch):
    put(rules_dir, "a", rule_text("a"))
    store, _ = make_store(rules_dir)
    store.reload()
    monkeypatch.setattr(store, "_reload_locked", lambda: False)  # skip the refresh: simulate the race
    put(rules_dir, "a", "id: [broken\n")
    with pytest.raises(RuleError):
        store.set_enabled("a", False)


# --- app wiring ------------------------------------------------------------------------------------


def test_lifespan_loads_seeds_and_applies_the_ruleset(app, settings):
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}):
        assert sorted(r.id for r in app.state.rules.current.rules) == EXAMPLE_IDS
        assert app.state.ruleset is app.state.rules.current
        assert (settings.rules_dir / "ejemplo-buenos-dias.yml").exists()


def test_ruleset_hooks_run_on_the_loop_for_every_change(app, settings):
    seen = []

    async def hook(ruleset):
        seen.append((threading.current_thread() is threading.main_thread(), len(ruleset.rules)))
        await asyncio.sleep(0)

    app.state.ruleset_hooks.append(hook)
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}):
        app.state.rules.write_rule("a", rule_text("a", then="- notify: {title: t}"))
        # startup load (the seeded examples), then the write
        assert seen[-1][1] == len(EXAMPLE_IDS) + 1 and len(seen) == 2
        assert all(
            on_main is False for on_main, _ in seen
        )  # ran on the portal's loop thread, not the caller's


def test_rule_disable_and_a_concurrent_write_both_complete(app, settings):
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    put(settings.rules_dir, "target", rule_text("target", then="- notify: {title: t}"))
    put(
        settings.rules_dir,
        "switch",
        rule_text("switch", then="- rule.disable: target", when="switch.go"),
    )
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        done = []

        def put_rule():
            app.state.rules.write_rule("other", rule_text("other", then="- notify: {title: t}"))
            done.append("put")

        t = threading.Thread(target=put_rule)
        t.start()
        c.portal.call(app.state.runner.handle_event, ev("switch.go"))
        t.join(10)
        assert done == ["put"]
        by_id = {r.id: r for r in app.state.rules.current.rules}
        assert by_id["target"].enabled is False and "other" in by_id


def test_bus_events_reach_the_runner(app, settings, conn):
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    put(settings.rules_dir, "r", rule_text("r", then="- rule.enable: r"))
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        c.portal.call(app.state.bus.publish, ev())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not conn.execute("SELECT 1 FROM rule_runs").fetchone():
            time.sleep(0.05)
        assert conn.execute("SELECT status FROM rule_runs").fetchone()[0] == "ok"


def test_startup_marks_interrupted_runs(settings, clock, conn):
    from app.main import create_app

    app = create_app(settings, clock)
    conn.execute("INSERT INTO rule_events (event, ts) VALUES ('{}', '2026-12-09T07:00:00Z')")
    conn.execute(
        "INSERT INTO rule_runs (rule, event_id, status, result, ts) "
        "VALUES ('r', 1, 'running', '{\"actions\": [{\"action\": \"notify\"}], \"would_stop\": false}', 't')"
    )
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}):
        row = conn.execute("SELECT status, error, result FROM rule_runs").fetchone()
    assert (row["status"], row["error"]) == ("error", "interrupted: service stopped during the run")
    assert "notify" in row["result"]


def test_build_app_helper_is_used(settings, clock):
    app = build_app(settings, clock, {})
    handle(app, ev())  # no rules: nothing happens


# --- reserved side files (specs/phone-signals/prd.md section 1.1) --------------------------------------


def test_reserved_files_are_neither_rules_nor_errors(rules_dir):
    put(rules_dir, "a", rule_text("a"))
    (rules_dir / "context.yml").write_text("networks: []\n", encoding="utf-8")
    (rules_dir / "commands.yml").write_text("not: a rule {{\n", encoding="utf-8")
    store, _ = make_store(rules_dir)
    store.start()
    assert [r.id for r in store.current.rules] == ["a"]
    assert store.current.errors == ()
    assert loader.RESERVED_FILES == {"context.yml", "commands.yml"}


def test_dir_holding_only_a_side_file_is_still_seeded_without_copying_side_files(tmp_path, rules_dir):
    ex = tmp_path / "ex"
    ex.mkdir()
    (ex / "one.yml").write_text(rule_text("one"), encoding="utf-8")
    (ex / "context.yml").write_text("places: [casa]\n", encoding="utf-8")
    (ex / "commands.yml").write_text("x: 1\n", encoding="utf-8")
    (rules_dir / "context.yml").write_text("places: []\n", encoding="utf-8")
    store, _ = make_store(rules_dir, example_dir=ex)
    store.start()
    assert [r.id for r in store.current.rules] == ["one"]
    assert (rules_dir / "context.yml").read_text(encoding="utf-8") == "places: []\n"
    assert not (rules_dir / "commands.yml").exists()


def test_empty_dir_seeding_does_not_copy_side_files(tmp_path, rules_dir):
    ex = tmp_path / "ex"
    ex.mkdir()
    (ex / "one.yml").write_text(rule_text("one"), encoding="utf-8")
    (ex / "context.yml").write_text("places: [casa]\n", encoding="utf-8")
    store, _ = make_store(rules_dir, example_dir=ex)
    store.start()
    assert sorted(p.name for p in rules_dir.glob("*.yml")) == ["one.yml"]


@pytest.mark.parametrize("rid", ["context", "commands"])
def test_write_rule_refuses_reserved_names(rules_dir, rid):
    store, _ = make_store(rules_dir)
    store.start()
    with pytest.raises(RuleError) as exc:
        store.write_rule(rid, rule_text(rid))
    assert exc.value.message == "'context' and 'commands' are reserved names"
    assert exc.value.path == "id"
    assert not (rules_dir / f"{rid}.yml").exists()


def test_watcher_ignores_side_file_edits(rules_dir):
    store, changes = make_store(rules_dir, debounce_ms=50)

    async def scenario():
        await asyncio.to_thread(store.start)
        base = len(changes)
        task = asyncio.create_task(store.watch())
        await asyncio.sleep(0.3)
        (rules_dir / "context.yml").write_text("places: []\n", encoding="utf-8")
        await asyncio.sleep(0.6)
        assert len(changes) == base
        put(rules_dir, "new", rule_text("new"))
        assert await _until(lambda: [r.id for r in store.current.rules] == ["new"], 2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
