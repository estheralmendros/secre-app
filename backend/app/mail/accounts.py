"""Email accounts file (specs/email-triage/prd.md "Accounts file"): startup I/O, read once by create_app.

Passwords live only here and in memory: never in ``repr``, logs or error messages. YAML parser errors are
re-raised with only the line/column (they quote the source, which holds the password).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

log = logging.getLogger(__name__)

Provider = Literal["gmail", "imap"]

MAX_ACCOUNTS = 5
NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
REQUIRED = ("name", "provider", "host", "user", "password")
OPTIONAL = ("port", "archive_folder")
DEFAULT_ARCHIVE_FOLDER = "Archive"
FOLDER_MAX = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

_FORBIDDEN_NAMES = frozenset(
    {
        "trash",
        "papelera",
        "deleted",
        "deleted messages",
        "deleted items",
        "elementos eliminados",
        "bin",
        "junk",
        "spam",
        "correo no deseado",
        "bulk mail",
    }
)
_FORBIDDEN_PREFIXES = ("[gmail]/", "[google mail]/")
_DELIMITERS = re.compile(r"[/.]")


@dataclass(frozen=True)
class EmailAccount:
    name: str
    provider: Provider
    host: str
    user: str
    password: str = field(repr=False)  # secret: never in repr or logs
    port: int = 993
    archive_folder: str | None = None  # imap: "Archive" when omitted; gmail: always None


def is_forbidden_folder(name: str) -> bool:
    """True for Trash/Spam/Junk-like destinations (moving mail there is deletion by another name).

    Compared case-insensitively after trimming: the last path segment (``/`` or ``.`` delimiter) against a
    blocklist, plus any full name under ``[Gmail]/`` or ``[Google Mail]/``. The server-side half of the ban
    (SPECIAL-USE ``\\Trash``/``\\Junk``) lives in the mailbox client."""
    folded = name.strip().casefold()
    if folded.startswith(_FORBIDDEN_PREFIXES):
        return True
    segments = [seg.strip() for seg in _DELIMITERS.split(folded) if seg.strip()]  # "Trash/" -> ["trash"]
    return bool(segments) and segments[-1] in _FORBIDDEN_NAMES


def folder_problem(folder: str) -> str | None:
    """Why ``folder`` is not a valid move/archive destination, or None."""
    if not folder or len(folder) > FOLDER_MAX:
        return f"a non-empty string of at most {FOLDER_MAX} characters"
    if _CONTROL.search(folder):
        return "no control characters"
    if folder.strip().casefold() == "inbox":
        return "INBOX is not a destination"
    if is_forbidden_folder(folder):
        return "trash and spam folders are not allowed destinations"
    return None


def _unreadable(path: Path) -> ValueError:
    return ValueError(
        f"{path}: cannot read the accounts file (permission denied); it needs owner root:assistant, "
        "mode 640, inside /etc/assistant owned root:assistant with mode 750"
    )


def _parse(path: Path, raw: bytes) -> Any:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{path}: the file is not valid UTF-8") from None
    yaml = YAML(typ="safe", pure=True)
    yaml.allow_duplicate_keys = False
    try:
        return yaml.load(text)
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        where = f"line {mark.line + 1}, column {mark.column + 1}" if mark else "unknown position"
        raise ValueError(f"{path}: invalid YAML at {where}") from None  # never chain: it quotes the source


def _string(path: Path, where: str, key: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path}: {where}: {key} must be a non-empty string")
    return value


def _account(path: Path, index: int, raw: Any) -> EmailAccount:
    where = f"accounts[{index}]"
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: {where} must be a mapping")
    if isinstance(raw.get("name"), str):
        where = f"{where} ({raw['name']})"
    for key in raw:
        if key not in REQUIRED + OPTIONAL:
            raise ValueError(f"{path}: {where}: unknown key {str(key)!r}")
    for key in REQUIRED:
        if key not in raw:
            raise ValueError(f"{path}: {where}: missing required key {key!r}")
    name = _string(path, where, "name", raw["name"])
    if not NAME_RE.fullmatch(name):
        raise ValueError(f"{path}: accounts[{index}]: name must match {NAME_RE.pattern}")
    provider = raw["provider"]
    if provider not in ("gmail", "imap"):
        raise ValueError(f"{path}: {where}: provider must be 'gmail' or 'imap'")
    host = _string(path, where, "host", raw["host"])
    if "/" in host or "://" in host or re.search(r"\s", host):
        raise ValueError(f"{path}: {where}: host must be a bare host name (no scheme, '/' or spaces)")
    port = raw.get("port", 993)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"{path}: {where}: port must be an integer from 1 to 65535")
    user = _string(path, where, "user", raw["user"])
    password = _string(path, where, "password", raw["password"])
    for key, secret in (("user", user), ("password", password)):
        if _CONTROL.search(secret):  # never echo the value
            raise ValueError(f"{path}: {where}: {key} must not contain control characters")
    archive = raw.get("archive_folder")
    if "archive_folder" in raw:
        if provider == "gmail":
            raise ValueError(f"{path}: {where}: archive_folder is not allowed for provider gmail")
        archive = _string(path, where, "archive_folder", archive).strip()
        problem = folder_problem(archive)
        if problem:
            raise ValueError(f"{path}: {where}: archive_folder is invalid: {problem}")
    elif provider == "imap":
        archive = DEFAULT_ARCHIVE_FOLDER
    return EmailAccount(
        name=name,
        provider=provider,
        host=host,
        user=user,
        password=password,
        port=port,
        archive_folder=archive,
    )


def load_accounts(path: Path | None, *, explicit: bool = False) -> tuple[EmailAccount, ...]:
    """The configured accounts; ``()`` (logged) when email is disabled.

    Disabled: ``path`` is None, the file is missing, or ``accounts`` is an empty list. An unreadable file
    (``PermissionError``) disables email with a WARNING when the path is the default one, and raises
    ``ValueError`` when ``explicit`` (the operator set ASSISTANT_EMAIL_ACCOUNTS). Any other problem raises
    ``ValueError`` naming the file, the account and the field.

    Both the existence check and the read sit inside the ``PermissionError`` handling: ``stat`` fails with
    EACCES when the parent directory is not searchable, before ``open`` is ever reached."""
    if path is None:
        log.info("email disabled: no accounts file configured")
        return ()
    try:
        try:
            path.stat()
            with path.open("rb") as fh:
                raw = fh.read()
        except (FileNotFoundError, NotADirectoryError):
            log.info("email disabled: %s not found", path)
            return ()
    except PermissionError:
        if explicit:
            raise _unreadable(path) from None
        log.warning(
            "email disabled: cannot read %s; re-run deploy/setup_assistant.sh (needs root:assistant 750 on "
            "/etc/assistant and root:assistant 640 on the file)",
            path,
        )
        return ()
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        raise ValueError(f"{path}: cannot read the accounts file ({reason})") from None
    data = _parse(path, raw)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: the top level must be a mapping with the key 'accounts'")
    for key in data:
        if key != "accounts":
            raise ValueError(f"{path}: unknown key {str(key)!r}")
    if "accounts" not in data:
        raise ValueError(f"{path}: missing required key 'accounts'")
    items = data["accounts"]
    if not isinstance(items, list):
        raise ValueError(f"{path}: accounts must be a list")
    if not items:
        log.info("email disabled: %s has no accounts", path)
        return ()
    if len(items) > MAX_ACCOUNTS:
        raise ValueError(f"{path}: accounts: at most {MAX_ACCOUNTS} accounts are allowed, got {len(items)}")
    accounts: list[EmailAccount] = []
    for index, raw_account in enumerate(items):
        account = _account(path, index, raw_account)
        if any(a.name == account.name for a in accounts):
            raise ValueError(f"{path}: accounts[{index}] ({account.name}): duplicate name {account.name!r}")
        accounts.append(account)
    log.info("email accounts loaded: %s", ", ".join(a.name for a in accounts))
    return tuple(accounts)
