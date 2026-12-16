"""SideFile: seed, keep-last-valid, missing file, hooks, watcher (prd.md section 1.2)."""

from __future__ import annotations

import asyncio
import datetime as dt
import time

import pytest

from app.rules.sidefile import SideFile, SideFileError, SideFileStatus

NOW = dt.datetime(2026, 12, 14, 8, 0, tzinfo=dt.UTC)


def parse(text: str) -> list[str]:
    if text.startswith("boom"):
        raise RuntimeError("bug")
    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        if line.startswith("bad"):
            raise SideFileError("bad line", n)
    return lines


@pytest.fixture
def paths(tmp_path):
    d = tmp_path / "rules"
    d.mkdir()
    ex = tmp_path / "ex.yml"
    ex.write_text("seed\n", encoding="utf-8")
    return d / "side.yml", ex


def make(path, example=None, **kw):
    kw.setdefault("debounce_ms", 50)
    return SideFile(path, parse, ["empty"], example=example, clock=lambda: NOW, **kw)


def test_current_is_empty_before_load_and_status_absent(paths):
    path, _ = paths
    sf = make(path)
    assert sf.current == ["empty"]
    assert sf.status == SideFileStatus("side.yml", False, None, None, None)


def test_start_seeds_when_missing_and_loads(paths):
    path, ex = paths
    sf = make(path, ex)
    sf.start()
    assert path.read_text(encoding="utf-8") == "seed\n"
    assert sf.current == ["seed"]
    assert sf.status == SideFileStatus("side.yml", True, None, None, NOW)


def test_start_never_overwrites(paths):
    path, ex = paths
    path.write_text("mine\n", encoding="utf-8")
    sf = make(path, ex)
    sf.start()
    assert path.read_text(encoding="utf-8") == "mine\n"
    assert sf.current == ["mine"]


def test_start_without_example_and_missing_file_is_empty(paths):
    path, _ = paths
    sf = make(path)
    sf.start()
    assert sf.current == ["empty"] and sf.status.present is False


def test_invalid_edit_keeps_previous_value_and_reports_line(paths):
    path, ex = paths
    sf = make(path, ex)
    sf.start()
    path.write_text("ok\nbad\n", encoding="utf-8")
    assert sf.reload() is False
    assert sf.current == ["seed"]
    st = sf.status
    assert (st.error, st.line, st.present) == ("bad line", 2, True)
    assert st.loaded_at == NOW


def test_fixing_the_file_clears_the_error(paths):
    path, ex = paths
    sf = make(path, ex)
    sf.start()
    path.write_text("bad\n", encoding="utf-8")
    sf.reload()
    path.write_text("good\n", encoding="utf-8")
    assert sf.reload() is True
    assert sf.current == ["good"] and sf.status.error is None and sf.status.line is None


def test_unexpected_exception_and_bad_utf8_keep_value(paths, caplog):
    path, ex = paths
    sf = make(path, ex)
    sf.start()
    path.write_text("boom\n", encoding="utf-8")
    assert sf.reload() is False
    assert sf.current == ["seed"] and "unexpected error" in sf.status.error
    assert "Traceback" in caplog.text
    path.write_bytes(b"\xff\xfe\x00bad")
    sf.reload()
    assert sf.current == ["seed"] and "UTF-8" in sf.status.error


def test_unreadable_file_is_reported_and_keeps_value(paths, monkeypatch):
    path, ex = paths
    sf = make(path, ex)
    sf.start()

    def boom(self):
        raise PermissionError("denied")

    monkeypatch.setattr(type(path), "read_bytes", boom)
    assert sf.reload() is False
    assert sf.current == ["seed"] and sf.status.present and sf.status.error == "cannot read file"


def test_unchanged_file_is_not_a_change(paths):
    path, ex = paths
    sf = make(path, ex)
    seen = []
    sf.on_change.append(seen.append)
    sf.start()
    assert sf.reload() is False
    assert seen == [["seed"]]


def test_deleting_the_file_yields_empty_without_error(paths):
    path, ex = paths
    sf = make(path, ex)
    seen = []
    sf.start()
    sf.on_change.append(seen.append)
    path.unlink()
    assert sf.reload() is True
    assert sf.current == ["empty"]
    assert sf.status == SideFileStatus("side.yml", False, None, None, sf.status.loaded_at)
    assert seen == [["empty"]]
    assert sf.reload() is False
    path.write_text("back\n", encoding="utf-8")
    assert sf.reload() is True and sf.current == ["back"]


def test_a_hook_failure_does_not_break_the_load(paths):
    path, ex = paths
    sf = make(path, ex)

    def hook(_v):
        raise ValueError("x")

    sf.on_change.append(hook)
    sf.start()
    assert sf.current == ["seed"]


def test_blocking_calls_refuse_the_event_loop(paths):
    path, ex = paths
    sf = make(path, ex)

    async def go():
        with pytest.raises(RuntimeError):
            sf.start()
        with pytest.raises(RuntimeError):
            sf.reload()

    asyncio.run(go())


async def _until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return predicate()


def test_watch_picks_up_live_edits_and_ignores_other_files(paths):
    path, ex = paths
    sf = make(path, ex)

    async def go():
        await asyncio.to_thread(sf.start)
        task = asyncio.create_task(sf.watch())
        await asyncio.sleep(0.3)
        path.write_text("v2\n", encoding="utf-8")
        assert await _until(lambda: sf.current == ["v2"], 2.0)
        path.write_text("bad\n", encoding="utf-8")
        assert await _until(lambda: sf.status.error == "bad line", 2.0)
        (path.parent / "other.yml").write_text("x\n", encoding="utf-8")
        await asyncio.sleep(0.3)
        assert sf.current == ["v2"]
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())


def test_watch_survives_awatch_failures(paths, monkeypatch, caplog):
    import watchfiles

    from app.rules import sidefile

    path, ex = paths
    sf = make(path, ex)
    monkeypatch.setattr(sidefile, "WATCH_RETRY_S", 0.05)
    real = watchfiles.awatch
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("inotify watch limit reached")
        return real(*a, **kw)

    monkeypatch.setattr(watchfiles, "awatch", flaky)

    async def go():
        await asyncio.to_thread(sf.start)
        task = asyncio.create_task(sf.watch())
        await asyncio.sleep(0.4)
        path.write_text("v2\n", encoding="utf-8")
        assert await _until(lambda: sf.current == ["v2"], 3.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert "side.yml watcher failed" in caplog.text


def test_commands_file_is_seeded_reloaded_live_and_keeps_last_valid(app, settings):
    cf = app.state.commands_file
    cf.start()
    assert [c.id for c in cf.current.commands][:2] == ["busca", "que-tengo"]  # seeded from rules.example
    good = (
        'commands:\n  - id: otro\n    pattern: "otro"\n    examples: ["otro"]\n'
        "    then:\n      - notify: {title: t}\n"
    )
    cf.path.write_text(good, encoding="utf-8")
    assert cf.reload() is True and [c.id for c in cf.current.commands] == ["otro"]
    cf.path.write_text(good.replace("notify", "no.existe"), encoding="utf-8")
    cf.reload()
    assert [c.id for c in cf.current.commands] == ["otro"]
    assert cf.status.error and cf.status.line
