"""Folder scanner (specs/local-search/prd3.md section 1): which files of a configured folder are indexable.

``walk_root`` (night run) and ``entry_for`` (watcher events, queue rows) share one predicate, so a file the
night walk would skip can never enter the index through the live path. Only stat/lstat/realpath here; a
link is never followed out of the root.
"""

from __future__ import annotations

import errno
import fnmatch
import logging
import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from app.search import config
from app.search.config import Folder
from app.search.extract import kind_for

log = logging.getLogger(__name__)

_forbidden_logged: set[str] = set()


@dataclass(frozen=True)
class ScanEntry:
    source_id: str  # f"{folder.name}/{rel}"
    rel: str  # POSIX path relative to the folder
    abspath: Path
    kind: str  # extract.kind_for
    mtime_ns: int
    size: int


def root_available(folder: Folder) -> bool:
    """The path is a directory with at least one entry (an empty mount point counts as unavailable) and
    still resolves to an allowed path (it may have been replaced by a symlink after the config loaded)."""
    if not config.folder_resolves_allowed(folder):
        if folder.name not in _forbidden_logged:
            _forbidden_logged.add(folder.name)
            log.error("search folder %s resolves to a forbidden path, skipped", folder.name)
        return False
    try:
        if not folder.path.is_dir():
            return False
        with os.scandir(folder.path) as it:
            return next(it, None) is not None
    except OSError:
        return False


def is_ignored(rel: str, patterns: tuple[str, ...]) -> bool:
    """A pattern without ``/`` matches any component name; one with ``/`` matches the whole ``rel``."""
    parts = rel.split("/")
    for pattern in patterns:
        if "/" in pattern:
            if fnmatch.fnmatchcase(rel, pattern):
                return True
        elif any(fnmatch.fnmatchcase(part, pattern) for part in parts):
            return True
    return False


def excluded(parts: tuple[str, ...] | list[str], patterns: tuple[str, ...]) -> bool:
    """Hidden component, or any prefix of the path (every ancestor directory included) ignored."""
    if any(part.startswith(".") for part in parts):
        return True
    return any(is_ignored("/".join(parts[: i + 1]), patterns) for i in range(len(parts)))


def _inside(real: str, root_real: str) -> bool:
    return os.path.normcase(real).startswith(os.path.normcase(root_real).rstrip(os.sep) + os.sep)


def _make_entry(
    folder: Folder,
    abspath: Path,
    parts: tuple[str, ...],
    extensions: frozenset[str],
    root_real: str,
) -> ScanEntry | None:
    """The shared per-file rules. ``parts`` are the components of the path relative to the folder."""
    if excluded(parts, folder.ignore):
        return None
    kind = kind_for(abspath, extensions)
    if kind is None:
        return None
    rel = "/".join(parts)
    try:
        rel.encode("utf-8")
        st = os.lstat(abspath)
        if stat.S_ISLNK(st.st_mode):
            real = os.path.realpath(abspath)
            if not _inside(real, root_real):
                return None
            target = Path(os.path.relpath(real, root_real)).parts
            if excluded(target, folder.ignore):  # e.g. x.md -> .git/notes.md
                return None
            st = os.stat(abspath)
        if not stat.S_ISREG(st.st_mode):
            return None
    except (OSError, UnicodeEncodeError, ValueError):
        return None
    return ScanEntry(f"{folder.name}/{rel}", rel, abspath, kind, st.st_mtime_ns, st.st_size)


def walk_root(
    folder: Folder, extensions: frozenset[str], incomplete: list[str] | None = None
) -> Iterator[ScanEntry]:
    """Entries of one folder in a deterministic order. Subtrees that could not be read are skipped and
    their relative paths appended to ``incomplete`` (``""`` = the whole folder): the caller must not purge
    rows below them."""
    root = os.fspath(folder.path)
    root_real = os.path.realpath(root)

    def onerror(exc: OSError) -> None:
        try:
            rel = Path(os.path.relpath(os.fsdecode(exc.filename), root)).as_posix()
        except (TypeError, ValueError):
            rel = "."
        rel = "" if rel == "." else rel
        name = errno.errorcode.get(exc.errno or 0, "OSError")
        log.warning("search walk error %s/%s: %s", folder.name, rel, name)
        if incomplete is not None:
            incomplete.append(rel)

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=onerror):
        rel_dir = Path(os.path.relpath(dirpath, root)).as_posix()
        prefix = () if rel_dir == "." else tuple(rel_dir.split("/"))
        dirnames[:] = sorted(d for d in dirnames if not excluded((*prefix, d), folder.ignore))
        for name in sorted(filenames):
            try:
                name.encode("utf-8")
            except UnicodeEncodeError:
                log.warning("search skipped undecodable name in %s", folder.name)
                continue
            entry = _make_entry(folder, Path(dirpath) / name, (*prefix, name), extensions, root_real)
            if entry is not None:
                yield entry


def entry_for(folder: Folder, abspath: Path, extensions: frozenset[str]) -> ScanEntry | None:
    """The single-file version of ``walk_root``'s rules; ``None`` when the walk would not yield it."""
    abspath = Path(abspath)
    try:
        parts = abspath.relative_to(folder.path).parts
    except ValueError:
        return None
    if not parts or any(part in ("", ".", "..") for part in parts):
        return None
    root_real = os.path.realpath(folder.path)
    # a symlinked directory on the way would let a regular file inside it escape the root
    expected_parent = os.path.join(root_real, *parts[:-1])
    actual_parent = os.path.realpath(abspath.parent)
    if os.path.normcase(actual_parent) != os.path.normcase(expected_parent):
        return None
    return _make_entry(folder, abspath, parts, extensions, root_real)


def needs_update(entry: ScanEntry, known: tuple[int, int, str | None] | None) -> bool:
    """True when unknown, or mtime_ns or size differ (pure). The caller then compares sha256."""
    return known is None or known[0] != entry.mtime_ns or known[1] != entry.size
