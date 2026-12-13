"""Search file (specs/local-search/prd.md "Configuration"): startup I/O, read once by create_app.

Nothing here is secret, but YAML parser errors are re-raised with only the line/column (they quote the
source). Paths are rendered into a systemd unit later, hence the strict character set of ``path_allowed``.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from app.rules.registry import validate_cron
from app.timeutil import MADRID

log = logging.getLogger(__name__)

DEFAULT_EXTENSIONS = ("md", "markdown", "txt", "pdf", "docx")
DEFAULT_NIGHT_CRON = "30 2 * * *"
FORBIDDEN_ROOTS = (
    "/home",
    "/root",
    "/run/user",
    "/var/lib/assistant",
    "/etc/assistant",
    "/opt/bank",
    "/etc/bank",
    "/var/lib/bank",
    "/proc",
    "/sys",
    "/dev",
    "/tmp",
    "/var/tmp",
)
MAX_FOLDERS = 20
FILE = "search.yml"

_EXT_HELP = ", ".join(DEFAULT_EXTENSIONS)
_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_PATH_RE = re.compile(r"/[A-Za-z0-9._/-]+")
_TOP_KEYS = ("folders", "extensions", "limits", "night_cron")
_FOLDER_KEYS = ("name", "path", "ignore")
# key -> (low, high); live_max_mb's upper bound is max_file_mb (checked separately)
_LIMIT_RANGES = {
    "max_file_mb": (1, 200),
    "max_text_kb": (64, 4096),
    "pdf_max_pages": (1, 1000),
    "live_max_mb": (0, 200),
    "indexer_as_mb": (128, 2048),
}


@dataclass(frozen=True)
class Folder:
    name: str
    path: Path  # as written (normalized, no trailing slash)
    ignore: tuple[str, ...]


@dataclass(frozen=True)
class Limits:
    max_file_mb: int = 20
    max_text_kb: int = 1024
    pdf_max_pages: int = 200
    live_max_mb: int = 2
    indexer_as_mb: int = 256


@dataclass(frozen=True)
class SearchConfig:
    folders: tuple[Folder, ...]
    extensions: frozenset[str]
    limits: Limits
    night_cron: str
    source_sha256: str  # sha256 of the exact file bytes parsed (the indexer checks it)

    def folder(self, name: str) -> Folder | None:
        return next((f for f in self.folders if f.name == name), None)


class SearchConfigError(ValueError):
    """The search file is unusable; the service refuses to start."""


def _norm(path: str) -> str:
    """Comparable form of a path: separators as '/', case-folded on Windows, no trailing slash."""
    text = os.path.normcase(path).replace("\\", "/")
    return text.rstrip("/") or "/"


def _well_formed(path: str) -> bool:
    if not _PATH_RE.fullmatch(path):
        return False
    return all(part not in ("", ".", "..") for part in path[1:].split("/"))


def _clear_of_forbidden(path: str) -> bool:
    here = _norm(path)
    for root in FORBIDDEN_ROOTS:
        variants = {_norm(root)}
        if os.path.exists(root):
            variants.add(_norm(os.path.realpath(root)))
        for forbidden in variants:
            ancestor = here == "/" or forbidden.startswith(here + "/")
            if here == forbidden or ancestor or here.startswith(forbidden + "/"):
                return False
    return True


def path_allowed(path: str) -> bool:
    """The "Allowed paths" rule on one string (pure): absolute, safe characters, no dot components, and
    neither equal to, under, nor an ancestor of any forbidden root."""
    return _well_formed(path) and _clear_of_forbidden(path)


def folder_resolves_allowed(folder: Folder) -> bool:
    """``realpath(folder.path)`` also passes ``path_allowed`` (True when the path does not exist)."""
    if not os.path.lexists(folder.path):
        return True
    return path_allowed(os.path.realpath(folder.path))


def _parse(raw: bytes) -> Any:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise SearchConfigError(f"{FILE}: the file is not valid UTF-8") from None
    yaml = YAML(typ="safe", pure=True)
    yaml.allow_duplicate_keys = False
    try:
        return yaml.load(text)
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        where = f"line {mark.line + 1}, column {mark.column + 1}" if mark else "unknown position"
        raise SearchConfigError(f"{FILE}: invalid YAML at {where}") from None  # never chain: quotes source


def _integer(key: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise SearchConfigError(f"{FILE}: {key} must be an integer from {low} to {high}")
    return value


def _check_keys(where: str, data: dict, allowed: tuple[str, ...]) -> None:
    for key in data:
        if key not in allowed:
            raise SearchConfigError(f"{FILE}: unknown key {str(key)[:40]!r}{where}")


def _folder(index: int, item: Any) -> Folder:
    label = f"folders[{index}]"
    if not isinstance(item, dict):
        raise SearchConfigError(f"{FILE}: {label} must be a mapping")
    _check_keys(f" in {label}", item, _FOLDER_KEYS)
    name = item.get("name")
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise SearchConfigError(
            f"{FILE}: {label}: name must match [a-z0-9][a-z0-9_-]{{0,31}} (got {str(name)[:40]!r})"
        )
    raw_path = item.get("path")
    if not isinstance(raw_path, str):
        raise SearchConfigError(f"{FILE}: folder {name!r}: path must be a string")
    path = raw_path.rstrip("/") if len(raw_path) > 1 else raw_path
    if not path_allowed(path):
        raise SearchConfigError(
            f"{FILE}: folder {name!r}: path {raw_path[:80]!r} is not allowed (absolute, only A-Z a-z 0-9 "
            ". _ / -, no . or .. component, and not /home, /root, /run/user, the assistant or bank dirs, "
            "/proc, /sys, /dev, nor a parent of them)"
        )
    ignore = item.get("ignore", [])
    if not isinstance(ignore, list) or not all(isinstance(g, str) and g for g in ignore):
        raise SearchConfigError(f"{FILE}: folder {name!r}: ignore must be a list of non-empty strings")
    folder = Folder(name, Path(path), tuple(ignore))
    if not folder_resolves_allowed(folder):
        raise SearchConfigError(
            f"{FILE}: folder {name!r}: {folder.path.as_posix()} resolves to {os.path.realpath(folder.path)}, "
            "which is not an allowed path"
        )
    return folder


def _folders(value: Any) -> tuple[Folder, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_FOLDERS:
        raise SearchConfigError(f"{FILE}: folders must be a list of 1 to {MAX_FOLDERS} entries")
    folders = tuple(_folder(i, item) for i, item in enumerate(value))
    real = {f.name: _norm(os.path.realpath(f.path)) if os.path.lexists(f.path) else None for f in folders}
    for i, one in enumerate(folders):
        a = _norm(one.path.as_posix())
        for other in folders[:i]:
            b = _norm(other.path.as_posix())
            if one.name == other.name:
                raise SearchConfigError(f"{FILE}: folder {one.name!r}: duplicate name")
            ra, rb = real[one.name], real[other.name]
            if (
                a == b
                or a.startswith(b + "/")
                or b.startswith(a + "/")
                or (
                    ra is not None
                    and rb is not None
                    and (ra == rb or ra.startswith(rb + "/") or rb.startswith(ra + "/"))
                )
            ):
                raise SearchConfigError(
                    f"{FILE}: folders {other.name!r} and {one.name!r} are equal or nested; use disjoint paths"
                )
    return folders


def _extensions(value: Any) -> frozenset[str]:
    if not isinstance(value, list) or not value:
        raise SearchConfigError(f"{FILE}: extensions must be a non-empty list of {_EXT_HELP}")
    out = set()
    for item in value:
        ext = item.lower().lstrip(".") if isinstance(item, str) else None
        if ext not in DEFAULT_EXTENSIONS:
            raise SearchConfigError(
                f"{FILE}: extensions: {str(item)[:20]!r} is not supported (use {_EXT_HELP})"
            )
        out.add(ext)
    return frozenset(out)


def _limits(value: Any) -> Limits:
    if not isinstance(value, dict):
        raise SearchConfigError(f"{FILE}: limits must be a mapping")
    _check_keys(" in limits", value, tuple(_LIMIT_RANGES))
    defaults = Limits()
    values = {key: getattr(defaults, key) for key in _LIMIT_RANGES}
    for key, item in value.items():
        low, high = _LIMIT_RANGES[key]
        values[key] = _integer(key, item, low, high)
    if values["live_max_mb"] > values["max_file_mb"]:
        raise SearchConfigError(f"{FILE}: live_max_mb must be at most max_file_mb ({values['max_file_mb']})")
    return Limits(**values)


def _night_cron(value: Any) -> str:
    try:
        validate_cron(value, MADRID)
    except ValueError as exc:
        raise SearchConfigError(f"{FILE}: night_cron: {exc}") from None
    return value


def load_search_config(path: Path | None, *, explicit: bool) -> SearchConfig | None:
    """The search configuration; ``None`` (logged) when document search is disabled.

    Disabled: ``path`` is None, the file is missing (an error when ``explicit``), or the document is empty
    or only comments. Any other problem, including an unreadable file, raises ``SearchConfigError``."""
    if path is None:
        log.info("search documents disabled (no search file configured)")
        return None
    try:
        with path.open("rb") as fh:
            raw = fh.read()
    except (FileNotFoundError, NotADirectoryError):
        if explicit:
            raise SearchConfigError(f"{path}: the search file does not exist") from None
        log.info("search documents disabled (no %s)", path)
        return None
    except PermissionError:
        raise SearchConfigError(
            f"{path}: cannot read the search file (permission denied); "
            "it needs owner root:assistant, mode 640"
        ) from None
    except OSError as exc:
        raise SearchConfigError(
            f"{path}: cannot read the search file ({exc.strerror or type(exc).__name__})"
        ) from None
    data = _parse(raw)
    if data is None:
        log.info("search documents disabled (%s is empty)", path)
        return None
    if not isinstance(data, dict):
        raise SearchConfigError(f"{FILE}: the top level must be a mapping")
    _check_keys("", data, _TOP_KEYS)
    if "folders" not in data:
        raise SearchConfigError(f"{FILE}: missing required key 'folders'")
    config = SearchConfig(
        folders=_folders(data["folders"]),
        extensions=_extensions(data["extensions"]) if "extensions" in data else frozenset(DEFAULT_EXTENSIONS),
        limits=_limits(data["limits"]) if "limits" in data else Limits(),
        night_cron=_night_cron(data["night_cron"]) if "night_cron" in data else DEFAULT_NIGHT_CRON,
        source_sha256=hashlib.sha256(raw).hexdigest(),
    )
    log.info("search configured: %d folder(s)", len(config.folders))
    return config
