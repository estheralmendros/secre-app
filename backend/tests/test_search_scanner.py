"""scanner.py: walk rules, entry_for parity, root_available, needs_update (prd3 section 1)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from app.search import config as search_config
from app.search import scanner
from app.search.config import DEFAULT_EXTENSIONS, Folder
from app.search.scanner import ScanEntry, entry_for, needs_update, root_available, walk_root

EXTENSIONS = frozenset(DEFAULT_EXTENSIONS)
IGNORE = ("borradores/*", "*.tmp")


@pytest.fixture(autouse=True)
def _posix_paths(monkeypatch):
    # temp paths on Windows are not POSIX paths; the character rule is covered by test_search_config
    monkeypatch.setattr(search_config, "_well_formed", lambda path: True)
    scanner._forbidden_logged.clear()


def _symlink(link: Path, target: Path) -> bool:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        return False
    return True


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def tree(tmp_path):
    """(folder, expected rel set, forbidden rel set) over the PRD's example tree."""
    root = tmp_path / "notas"
    for rel in (".git/x.md", ".hidden.md", "a/b.md", "c.odt", "borradores/x.md", "tmp.tmp"):
        _write(root / rel)
    _write(root / "a" / "b.MD")
    (root / "dir.md").mkdir()
    outside = _write(tmp_path / "outside" / "secret.txt", "secret")
    other = _write(tmp_path / "otras" / "o.md")
    expected = {"a/b.md"}
    if len(os.listdir(root / "a")) == 2:  # case-sensitive file system
        expected.add("a/b.MD")
    if _symlink(root / "p.txt", outside) and _symlink(root / "o.md", other):
        assert _symlink(root / "enlace.md", Path("a") / "b.md")
        expected.add("enlace.md")
    return Folder("notas", root, IGNORE), expected


def test_walk_returns_only_expected_entries(tree):
    folder, expected = tree
    entries = list(walk_root(folder, EXTENSIONS))
    assert {e.rel for e in entries} == expected
    assert [e.source_id for e in entries] == [f"notas/{e.rel}" for e in entries]
    assert {e.kind for e in entries} == {"md"}
    assert all(e.size == 1 for e in entries)


def test_walk_is_deterministic(tree):
    folder, _ = tree
    first = [e.rel for e in walk_root(folder, EXTENSIONS)]
    assert first == [e.rel for e in walk_root(folder, EXTENSIONS)]


def test_entry_for_matches_walk_on_every_path(tree):
    folder, _ = tree
    walked = {e.rel: e for e in walk_root(folder, EXTENSIONS)}
    seen = 0
    for dirpath, dirnames, filenames in os.walk(folder.path):
        for name in dirnames + filenames:
            path = Path(dirpath) / name
            rel = path.relative_to(folder.path).as_posix()
            got = entry_for(folder, path, EXTENSIONS)
            assert got == walked.get(rel), rel
            seen += 1
    assert seen >= 8


def test_entry_for_rejections(tree, tmp_path):
    folder, expected = tree
    root = folder.path
    for rel in (".hidden.md", "borradores/x.md", "c.odt", "dir.md", ".git/x.md", "tmp.tmp", "nope.md"):
        assert entry_for(folder, root / rel, EXTENSIONS) is None, rel
    assert entry_for(folder, tmp_path / "outside" / "secret.txt", EXTENSIONS) is None
    assert entry_for(folder, root / ".." / "outside" / "secret.txt", EXTENSIONS) is None
    assert entry_for(folder, root / "a" / "b.md", EXTENSIONS).source_id == "notas/a/b.md"
    if "enlace.md" in expected:
        assert entry_for(folder, root / "p.txt", EXTENSIONS) is None
        assert entry_for(folder, root / "o.md", EXTENSIONS) is None
        assert entry_for(folder, root / "enlace.md", EXTENSIONS) is not None


def test_entry_for_refuses_a_symlinked_directory_on_the_way(tmp_path):
    root = tmp_path / "notas"
    root.mkdir()
    _write(tmp_path / "fuera" / "s.md", "secret")
    if not _symlink(root / "d", tmp_path / "fuera"):
        pytest.skip("symlinks unavailable")
    folder = Folder("notas", root, ())
    assert entry_for(folder, root / "d" / "s.md", EXTENSIONS) is None
    assert list(walk_root(folder, EXTENSIONS)) == []


def test_extension_filter_and_case(tmp_path):
    root = tmp_path / "n"
    _write(root / "A.TXT")
    _write(root / "b.md")
    folder = Folder("n", root, ())
    assert [e.rel for e in walk_root(folder, frozenset({"txt"}))] == ["A.TXT"]
    assert entry_for(folder, root / "b.md", frozenset({"txt"})) is None


def test_ignore_globs(tmp_path):
    assert scanner.is_ignored("x/node_modules/y.md", ("node_modules",))
    assert scanner.is_ignored("~$doc.txt", ("~$*",))
    assert scanner.is_ignored("borradores/sub/x.md", ("borradores/*",))
    assert not scanner.is_ignored("otros/x.md", ("borradores/*",))
    assert not scanner.is_ignored("a/B.TMP", ("*.tmp",))  # case-sensitive


def test_walk_error_marks_subtree_incomplete(tmp_path, monkeypatch, caplog):
    root = tmp_path / "n"
    _write(root / "ok.md")
    _write(root / "bad" / "x.md")
    folder = Folder("n", root, ())
    real_scandir = os.scandir

    def scandir(path="."):
        if os.path.basename(str(path)) == "bad":
            raise PermissionError(13, "denied", str(path))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    incomplete: list[str] = []
    with caplog.at_level(logging.WARNING):
        entries = list(walk_root(folder, EXTENSIONS, incomplete))
    assert [e.rel for e in entries] == ["ok.md"]
    assert incomplete == ["bad"]
    assert "search walk error n/bad: EACCES" in caplog.text


def test_undecodable_name_is_skipped_without_logging_it(tmp_path, monkeypatch, caplog):
    root = tmp_path / "n"
    _write(root / "ok.md")
    folder = Folder("n", root, ())
    monkeypatch.setattr(os, "walk", lambda *a, **k: iter([(str(root), [], ["\udcff.md", "ok.md"])]))
    with caplog.at_level(logging.WARNING):
        assert [e.rel for e in walk_root(folder, EXTENSIONS)] == ["ok.md"]
    assert "search skipped undecodable name in n" in caplog.text
    assert "udcff" not in caplog.text


def test_root_available(tmp_path, caplog):
    assert not root_available(Folder("n", tmp_path / "missing", ()))
    afile = _write(tmp_path / "f.txt")
    assert not root_available(Folder("n", afile, ()))
    empty = tmp_path / "empty"
    empty.mkdir()
    assert not root_available(Folder("n", empty, ()))
    _write(empty / "x.md")
    assert root_available(Folder("n", empty, ()))


def test_root_available_false_for_a_link_into_a_forbidden_root(tmp_path, monkeypatch, caplog):
    forbidden = tmp_path / "prohibido"
    _write(forbidden / "x.md")
    link = tmp_path / "enlace"
    if not _symlink(link, forbidden):
        pytest.skip("symlinks unavailable")
    monkeypatch.setattr(search_config, "FORBIDDEN_ROOTS", (forbidden.as_posix(),))
    folder = Folder("n", link, ())
    with caplog.at_level(logging.ERROR):
        assert not root_available(folder)
        assert not root_available(folder)
    assert caplog.text.count("search folder n resolves to a forbidden path, skipped") == 1


@pytest.mark.parametrize(
    ("known", "expected"),
    [
        (None, True),
        ((10, 5, "h"), False),
        ((11, 5, "h"), True),
        ((10, 6, "h"), True),
        ((10, 5, None), False),
    ],
)
def test_needs_update(known, expected):
    entry = ScanEntry("n/a.md", "a.md", Path("a.md"), "md", 10, 5)
    assert needs_update(entry, known) is expected


def test_symlinked_file_into_a_hidden_subtree_is_refused(tmp_path):
    root = tmp_path / "notas"
    _write(root / ".git" / "notes.md", "secret")
    _write(root / "ok.md")
    if not _symlink(root / "x.md", root / ".git" / "notes.md"):
        pytest.skip("symlinks unavailable")
    folder = Folder("notas", root, ())
    assert [e.rel for e in walk_root(folder, EXTENSIONS)] == ["ok.md"]
    assert entry_for(folder, root / "x.md", EXTENSIONS) is None
    ignoring = Folder("notas", root, ("privado",))
    _write(root / "privado" / "p.md", "p")
    assert _symlink(root / "y.md", root / "privado" / "p.md")
    assert "y.md" not in [e.rel for e in walk_root(ignoring, EXTENSIONS)]
