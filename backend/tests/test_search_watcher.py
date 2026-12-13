"""watcher.py: awatch over the available folders with the scanner's filter (prd3 section 4)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest
from watchfiles import Change

from app.search import config as search_config
from app.search import scanner, watcher
from app.search.config import DEFAULT_EXTENSIONS, DEFAULT_NIGHT_CRON, Folder, Limits, SearchConfig
from app.search.watcher import FolderWatcher


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(search_config, "_well_formed", lambda path: True)
    monkeypatch.setattr(watcher, "DEBOUNCE_MS", 300)
    scanner._forbidden_logged.clear()


def make_config(*folders: Folder) -> SearchConfig:
    return SearchConfig(folders, frozenset(DEFAULT_EXTENSIONS), Limits(), DEFAULT_NIGHT_CRON, "0" * 64)


class Recorder:
    def __init__(self):
        self.changed: list[tuple[str, Path]] = []
        self.deleted: list[tuple[str, Path]] = []
        self.seen = asyncio.Event()

    async def on_change(self, name, path):
        self.changed.append((name, Path(path)))
        self.seen.set()

    async def on_delete(self, name, path):
        self.deleted.append((name, Path(path)))
        self.seen.set()


async def next_event(rec: Recorder, timeout: float = 5.0) -> None:
    await asyncio.wait_for(rec.seen.wait(), timeout)
    rec.seen.clear()


def test_real_awatch_change_ignored_and_delete(tmp_path):
    root = tmp_path / "notas"
    root.mkdir()
    (root / "keep.md").write_text("x", encoding="utf-8")
    folder = Folder("notas", root, ("*.tmp",))
    rec = Recorder()

    async def scenario():
        stop = asyncio.Event()
        fw = FolderWatcher(make_config(folder), rec.on_change, rec.on_delete)
        task = asyncio.create_task(fw.run([folder], stop))
        await asyncio.sleep(0.5)  # let the OS watch start
        (root / ".x.md").write_text("h", encoding="utf-8")
        (root / "x.tmp").write_text("t", encoding="utf-8")
        (root / "c.odt").write_text("o", encoding="utf-8")
        (root / "a.md").write_text("hola", encoding="utf-8")
        await next_event(rec)
        await asyncio.sleep(0.8)  # any late batch
        assert [p.name for _, p in rec.changed] == ["a.md"]
        assert rec.changed[0][0] == "notas"
        assert rec.deleted == []
        (root / "a.md").unlink()
        await next_event(rec)
        assert [p.name for _, p in rec.deleted] == ["a.md"]
        stop.set()
        await asyncio.wait_for(task, 5)

    asyncio.run(scenario())


class FakeAwatch:
    def __init__(self, batches=None, error=None):
        self.batches, self.error, self.kwargs, self.paths = batches or [], error, None, None

    def __call__(self, *paths, **kwargs):
        self.paths, self.kwargs = paths, kwargs
        return self._gen()

    async def _gen(self):
        for batch in self.batches:
            yield batch
        if self.error is not None:
            raise self.error


def test_awatch_arguments_and_paths_outside_roots_dropped(tmp_path, monkeypatch):
    root = tmp_path / "notas"
    root.mkdir()
    folder = Folder("notas", root, ())
    fake = FakeAwatch(
        [
            {
                (Change.added, str(root / "a.md")),
                (Change.modified, str(root / "a.md")),
                (Change.deleted, str(root / "gone.md")),
                (Change.added, str(tmp_path / "other" / "b.md")),
                (Change.added, str(root / ".hidden.md")),
            }
        ]
    )
    monkeypatch.setattr(watcher, "awatch", fake)
    rec = Recorder()
    stop = asyncio.Event()
    asyncio.run(FolderWatcher(make_config(folder), rec.on_change, rec.on_delete).run([folder], stop))
    assert fake.paths == (str(root),)
    assert fake.kwargs["debounce"] == 300 and fake.kwargs["recursive"] is True
    assert fake.kwargs["stop_event"] is stop
    assert [p.name for _, p in rec.changed] == ["a.md"]  # added+modified of one path: one call
    assert [p.name for _, p in rec.deleted] == ["gone.md"]
    flt = fake.kwargs["watch_filter"]
    assert flt(Change.added, str(root / "a.md")) is True
    assert flt(Change.added, str(root / "a.odt")) is False
    assert flt(Change.added, str(tmp_path / "other" / "b.md")) is False


def test_default_debounce_is_1600(monkeypatch):
    monkeypatch.undo()
    assert watcher.DEBOUNCE_MS == 1600


def test_awatch_exception_is_logged_and_returns(tmp_path, monkeypatch, caplog):
    folder = Folder("notas", tmp_path, ())
    monkeypatch.setattr(watcher, "awatch", FakeAwatch(error=OSError("inotify limit")))
    rec = Recorder()
    with caplog.at_level(logging.WARNING, logger="app.search.watcher"):
        asyncio.run(
            FolderWatcher(make_config(folder), rec.on_change, rec.on_delete).run([folder], asyncio.Event())
        )
    assert "search watcher stopped: OSError" in caplog.text


def test_a_failing_callback_does_not_stop_the_watcher(tmp_path, monkeypatch, caplog):
    folder = Folder("notas", tmp_path, ())
    batches = [{(Change.added, str(tmp_path / "a.md"))}, {(Change.added, str(tmp_path / "b.md"))}]
    monkeypatch.setattr(watcher, "awatch", FakeAwatch(batches))
    calls = []

    async def boom(name, path):
        calls.append(Path(path).name)
        raise RuntimeError("x")

    async def noop(name, path):
        pass

    with caplog.at_level(logging.WARNING, logger="app.search.watcher"):
        asyncio.run(FolderWatcher(make_config(folder), boom, noop).run([folder], asyncio.Event()))
    assert calls == ["a.md", "b.md"]
    assert "search watcher stopped" not in caplog.text


def test_mixed_batch_for_one_path_calls_both_callbacks(tmp_path, monkeypatch):
    folder = Folder("notas", tmp_path, ())
    path = str(tmp_path / "a.md")
    monkeypatch.setattr(watcher, "awatch", FakeAwatch([{(Change.modified, path), (Change.deleted, path)}]))
    rec = Recorder()
    asyncio.run(
        FolderWatcher(make_config(folder), rec.on_change, rec.on_delete).run([folder], asyncio.Event())
    )
    assert [p.name for _, p in rec.changed] == ["a.md"]
    assert [p.name for _, p in rec.deleted] == ["a.md"]
