"""Settings from environment variables (prd core-platform, "Configuration").

Relative paths (ASSISTANT_DB_PATH, ASSISTANT_RULES_DIR, ASSISTANT_BACKUP_DIR, ASSISTANT_EMAIL_ACCOUNTS,
ASSISTANT_CALENDAR_CONFIG, ASSISTANT_SEARCH_CONFIG, ASSISTANT_SEARCH_DB)
are anchored to ``backend/`` (BACKEND_DIR), never to the working directory. Bad values raise
``ValueError`` naming the variable: the service refuses to start.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent

DEFAULT_EMAIL_ACCOUNTS = "/etc/assistant/email-accounts.yml"
DEFAULT_CALENDAR_CONFIG = "/etc/assistant/calendar.yml"
DEFAULT_SEARCH_CONFIG = "/etc/assistant/search.yml"
MAX_DB_POOL_SIZE = 64
MAX_RETENTION_DAYS = 3650
MAX_RATE_PER_MINUTE = 6000
MAX_RATE_BURST = 1000


def _anchored(path: Path) -> Path:
    return path if path.is_absolute() else BACKEND_DIR / path


def _int(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    """A decimal integer in ``[low, high]``; a blank value keeps the default."""
    value = env.get(name, "").strip()
    if not value:
        return default
    if not value.isdecimal() or not low <= int(value) <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}, got {value!r}")
    return int(value)


def _csv(value: str) -> tuple[str, ...]:
    return tuple(item for item in (p.strip().lower() for p in value.split(",")) if item)


def _check_http(name: str, url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{name} must be an http:// or https:// URL with a host, got {url!r}")
    return url


def _check_https(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError(f"ASSISTANT_PUBLIC_URL must be an https:// URL with a host, got {url!r}")
    return url.rstrip("/")


@dataclass(frozen=True)
class Settings:
    db_path: Path
    rules_dir: Path
    tailscale_logins: tuple[str, ...]
    public_url: str | None = None
    ntfy_url: str = "http://127.0.0.1:8002"
    ntfy_token: str = field(default="", repr=False)  # secret: never in repr or logs
    ntfy_topic: str = "asistente"
    webhook_hosts: tuple[str, ...] = ()
    backup_dir: Path | None = None
    backup_recipient: str = ""
    retention_days: int = 90
    rate_per_minute: int = 60
    rate_burst: int = 30
    db_pool_size: int = 8  # also the size of the async db_slot limiter
    log_level: str = "INFO"
    tmp_dir: Path | None = None  # None -> <parent of db_path>/tmp
    email_accounts_path: Path | None = None  # None: email disabled (the default of tests)
    email_accounts_explicit: bool = False  # True when ASSISTANT_EMAIL_ACCOUNTS was set: unreadable = error
    calendar_config_path: Path | None = None  # None: calendar disabled (the default of tests)
    calendar_config_explicit: bool = False  # True when ASSISTANT_CALENDAR_CONFIG was set
    search_config_path: Path | None = None  # None: documents disabled (the default of tests)
    search_config_explicit: bool = False  # True when ASSISTANT_SEARCH_CONFIG was set
    search_db_path: Path | None = None  # None -> <dir of db_path>/search.db

    def __post_init__(self) -> None:
        logins = tuple(login.strip().lower() for login in self.tailscale_logins if login.strip())
        if not logins:
            raise ValueError("ASSISTANT_TAILSCALE_LOGINS is required: list at least one Tailscale login")
        db_path = _anchored(Path(self.db_path))
        tmp_dir = db_path.parent / "tmp" if self.tmp_dir is None else _anchored(Path(self.tmp_dir))
        db_dir = Path(os.path.normpath(db_path.parent))
        if db_dir.is_relative_to(Path(os.path.normpath(tmp_dir))):
            raise ValueError(
                f"the temp dir ({tmp_dir}) must not be the directory of ASSISTANT_DB_PATH ({db_path}) "
                "or one of its parents; use a subdirectory such as <db dir>/tmp"
            )
        object.__setattr__(self, "tailscale_logins", logins)
        object.__setattr__(self, "db_path", db_path)
        object.__setattr__(self, "tmp_dir", tmp_dir)
        object.__setattr__(self, "rules_dir", _anchored(Path(self.rules_dir)))
        if self.backup_dir is not None:
            object.__setattr__(self, "backup_dir", _anchored(Path(self.backup_dir)))
        if self.email_accounts_path is not None:
            object.__setattr__(self, "email_accounts_path", _anchored(Path(self.email_accounts_path)))
        if self.calendar_config_path is not None:
            object.__setattr__(self, "calendar_config_path", _anchored(Path(self.calendar_config_path)))
        if self.search_config_path is not None:
            object.__setattr__(self, "search_config_path", _anchored(Path(self.search_config_path)))
        search_db = db_path.parent / "search.db" if self.search_db_path is None else Path(self.search_db_path)
        search_db = _anchored(search_db)
        if os.path.normcase(os.path.normpath(search_db)) == os.path.normcase(os.path.normpath(db_path)):
            raise ValueError(
                f"ASSISTANT_SEARCH_DB must not be the same file as ASSISTANT_DB_PATH ({db_path})"
            )
        object.__setattr__(self, "search_db_path", search_db)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ
        public_url = env.get("ASSISTANT_PUBLIC_URL", "").strip()
        level = env.get("ASSISTANT_LOG_LEVEL", "").strip().upper() or "INFO"
        if not isinstance(logging.getLevelName(level), int):
            raise ValueError(f"ASSISTANT_LOG_LEVEL must be a logging level name, got {level!r}")
        backup_dir = env.get("ASSISTANT_BACKUP_DIR", "").strip()
        email_accounts = env.get("ASSISTANT_EMAIL_ACCOUNTS", "").strip()
        calendar_config = env.get("ASSISTANT_CALENDAR_CONFIG", "").strip()
        search_config = env.get("ASSISTANT_SEARCH_CONFIG", "").strip()
        search_db = env.get("ASSISTANT_SEARCH_DB", "").strip()
        return cls(
            db_path=Path(env.get("ASSISTANT_DB_PATH") or "/var/lib/assistant/assistant.db"),
            rules_dir=Path(env.get("ASSISTANT_RULES_DIR") or "/var/lib/assistant/rules"),
            tailscale_logins=_csv(env.get("ASSISTANT_TAILSCALE_LOGINS", "")),
            public_url=_check_https(public_url) if public_url else None,
            ntfy_url=_check_http(
                "ASSISTANT_NTFY_URL", env.get("ASSISTANT_NTFY_URL", "").strip() or "http://127.0.0.1:8002"
            ),
            ntfy_token=env.get("ASSISTANT_NTFY_TOKEN", "").strip(),
            ntfy_topic=env.get("ASSISTANT_NTFY_TOPIC", "").strip() or "asistente",
            webhook_hosts=_csv(env.get("ASSISTANT_WEBHOOK_HOSTS", "")),
            backup_dir=Path(backup_dir) if backup_dir else None,
            backup_recipient=env.get("ASSISTANT_BACKUP_RECIPIENT", "").strip(),
            retention_days=_int(env, "ASSISTANT_RETENTION_DAYS", 90, 1, MAX_RETENTION_DAYS),
            rate_per_minute=_int(env, "ASSISTANT_RATE_PER_MINUTE", 60, 1, MAX_RATE_PER_MINUTE),
            rate_burst=_int(env, "ASSISTANT_RATE_BURST", 30, 1, MAX_RATE_BURST),
            db_pool_size=_int(env, "ASSISTANT_DB_POOL_SIZE", 8, 1, MAX_DB_POOL_SIZE),
            log_level=level,
            email_accounts_path=Path(email_accounts or DEFAULT_EMAIL_ACCOUNTS),
            email_accounts_explicit=bool(email_accounts),
            calendar_config_path=Path(calendar_config or DEFAULT_CALENDAR_CONFIG),
            calendar_config_explicit=bool(calendar_config),
            search_config_path=Path(search_config or DEFAULT_SEARCH_CONFIG),
            search_config_explicit=bool(search_config),
            search_db_path=Path(search_db) if search_db else None,
        )
