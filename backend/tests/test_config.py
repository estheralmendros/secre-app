import os
from pathlib import Path

import pytest

from app.config import BACKEND_DIR, Settings
from tests.conftest import LOGIN

ROOT = Path(os.path.abspath(os.sep))
LOGINS = {"ASSISTANT_TAILSCALE_LOGINS": "Me@Example.com"}


def p(posix: str) -> str:
    """'/x/y/a.db' -> an absolute path on this OS (so Windows does not anchor it to backend/)."""
    return str(ROOT.joinpath(*posix.strip("/").split("/")))


def env(**extra: str) -> dict[str, str]:
    return {**LOGINS, **extra}


def test_defaults():
    s = Settings.from_env(env())
    assert s.db_path.name == "assistant.db"
    assert s.tmp_dir == s.db_path.parent / "tmp"
    assert s.rules_dir.name == "rules"
    assert s.tailscale_logins == ("me@example.com",)
    assert s.public_url is None
    assert s.ntfy_url == "http://127.0.0.1:8002"
    assert s.ntfy_token == ""
    assert s.ntfy_topic == "asistente"
    assert s.webhook_hosts == ()
    assert s.backup_dir is None
    assert s.backup_recipient == ""
    assert s.retention_days == 90
    assert s.rate_per_minute == 60
    assert s.rate_burst == 30
    assert s.db_pool_size == 8
    assert s.log_level == "INFO"


def test_all_variables_are_read():
    s = Settings.from_env(
        {
            "ASSISTANT_DB_PATH": p("/x/y/a.db"),
            "ASSISTANT_RULES_DIR": p("/x/rules"),
            "ASSISTANT_TAILSCALE_LOGINS": " A@x.com, b@X.com ,,",
            "ASSISTANT_PUBLIC_URL": "https://pi.tailnet.ts.net:8443/",
            "ASSISTANT_NTFY_URL": "http://127.0.0.1:9",
            "ASSISTANT_NTFY_TOKEN": "tk_secret",
            "ASSISTANT_NTFY_TOPIC": "t",
            "ASSISTANT_WEBHOOK_HOSTS": "Hooks.Example.com, b.example.com",
            "ASSISTANT_BACKUP_DIR": p("/mnt/backup"),
            "ASSISTANT_BACKUP_RECIPIENT": "age1abc",
            "ASSISTANT_RETENTION_DAYS": "30",
            "ASSISTANT_RATE_PER_MINUTE": "10",
            "ASSISTANT_RATE_BURST": "5",
            "ASSISTANT_DB_POOL_SIZE": "3",
            "ASSISTANT_LOG_LEVEL": "debug",
        }
    )
    assert s.db_path == Path(p("/x/y/a.db"))
    assert s.tmp_dir == Path(p("/x/y/tmp"))
    assert s.rules_dir == Path(p("/x/rules"))
    assert s.tailscale_logins == ("a@x.com", "b@x.com")
    assert s.public_url == "https://pi.tailnet.ts.net:8443"
    assert s.ntfy_url == "http://127.0.0.1:9"
    assert s.ntfy_token == "tk_secret"
    assert s.ntfy_topic == "t"
    assert s.webhook_hosts == ("hooks.example.com", "b.example.com")
    assert s.backup_dir == Path(p("/mnt/backup"))
    assert s.backup_recipient == "age1abc"
    assert (s.retention_days, s.rate_per_minute, s.rate_burst, s.db_pool_size) == (30, 10, 5, 3)
    assert s.log_level == "DEBUG"


def test_relative_paths_are_anchored_to_backend_dir_not_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Settings.from_env(env(ASSISTANT_DB_PATH="data/dev/a.db", ASSISTANT_RULES_DIR="data/rules"))
    assert s.db_path == BACKEND_DIR / "data" / "dev" / "a.db"
    assert s.tmp_dir == BACKEND_DIR / "data" / "dev" / "tmp"
    assert s.rules_dir == BACKEND_DIR / "data" / "rules"


@pytest.mark.parametrize("value", [None, "", "  ", " , "])
def test_missing_or_empty_tailscale_logins_fails_closed(value):
    e = {} if value is None else {"ASSISTANT_TAILSCALE_LOGINS": value}
    with pytest.raises(ValueError, match="ASSISTANT_TAILSCALE_LOGINS"):
        Settings.from_env(e)


def test_direct_construction_also_requires_logins(tmp_path):
    with pytest.raises(ValueError, match="ASSISTANT_TAILSCALE_LOGINS"):
        Settings(db_path=tmp_path / "a.db", rules_dir=tmp_path / "r", tailscale_logins=())


@pytest.mark.parametrize("url", ["http://pi.ts.net", "pi.ts.net", "ftp://x", "https://", "https:///x"])
def test_public_url_must_be_https(url):
    with pytest.raises(ValueError, match="ASSISTANT_PUBLIC_URL"):
        Settings.from_env(env(ASSISTANT_PUBLIC_URL=url))


def test_blank_public_url_is_none():
    assert Settings.from_env(env(ASSISTANT_PUBLIC_URL="  ")).public_url is None


@pytest.mark.parametrize(
    ("var", "value"),
    [
        ("ASSISTANT_RETENTION_DAYS", "0"),
        ("ASSISTANT_RETENTION_DAYS", "3651"),
        ("ASSISTANT_RETENTION_DAYS", "abc"),
        ("ASSISTANT_RATE_PER_MINUTE", "0"),
        ("ASSISTANT_RATE_PER_MINUTE", "-1"),
        ("ASSISTANT_RATE_BURST", "0"),
        ("ASSISTANT_RATE_BURST", "2.5"),
        ("ASSISTANT_DB_POOL_SIZE", "0"),
        ("ASSISTANT_DB_POOL_SIZE", "65"),
        ("ASSISTANT_DB_POOL_SIZE", "²"),
        ("ASSISTANT_LOG_LEVEL", "LOUD"),
    ],
)
def test_out_of_range_values_name_the_variable(var, value):
    with pytest.raises(ValueError, match=var):
        Settings.from_env(env(**{var: value}))


@pytest.mark.parametrize(
    ("var", "attr", "default"),
    [
        ("ASSISTANT_RETENTION_DAYS", "retention_days", 90),
        ("ASSISTANT_RATE_PER_MINUTE", "rate_per_minute", 60),
        ("ASSISTANT_RATE_BURST", "rate_burst", 30),
        ("ASSISTANT_DB_POOL_SIZE", "db_pool_size", 8),
    ],
)
def test_blank_numbers_keep_the_default(var, attr, default):
    assert getattr(Settings.from_env(env(**{var: " "})), attr) == default


def test_range_edges_are_accepted():
    s = Settings.from_env(env(ASSISTANT_RETENTION_DAYS="3650", ASSISTANT_DB_POOL_SIZE="64"))
    assert (s.retention_days, s.db_pool_size) == (3650, 64)


def test_tmp_dir_defaults_next_to_the_db_and_never_contains_it(tmp_path):
    s = Settings(db_path=tmp_path / "a.db", rules_dir=tmp_path / "r", tailscale_logins=("a@x.com",))
    assert s.tmp_dir == tmp_path / "tmp"
    with pytest.raises(ValueError, match="tmp"):
        Settings(
            db_path=tmp_path / "a.db", rules_dir=tmp_path, tailscale_logins=("a@x.com",), tmp_dir=tmp_path
        )


def test_repr_hides_secrets_and_str_too():
    s = Settings.from_env(env(ASSISTANT_NTFY_TOKEN="tk_supersecret"))
    assert "tk_supersecret" not in repr(s)
    assert "tk_supersecret" not in str(s)
    assert "ntfy_token" not in repr(s)


@pytest.mark.parametrize("url", ["ftp://127.0.0.1:8002", "not a url", "http://", "127.0.0.1:8002"])
def test_ntfy_url_must_be_an_http_url_with_a_host(tmp_path, url):
    env = {
        "ASSISTANT_DB_PATH": str(tmp_path / "a.db"),
        "ASSISTANT_RULES_DIR": str(tmp_path / "rules"),
        "ASSISTANT_TAILSCALE_LOGINS": LOGIN,
        "ASSISTANT_NTFY_URL": url,
    }
    with pytest.raises(ValueError, match="ASSISTANT_NTFY_URL"):
        Settings.from_env(env)


# --- email accounts file (specs/email-triage/prd.md "Configuration") ---------------------------------


def test_email_accounts_default_path_is_not_explicit():
    from app.config import _anchored

    for e in (env(), env(ASSISTANT_EMAIL_ACCOUNTS=""), env(ASSISTANT_EMAIL_ACCOUNTS="   ")):
        s = Settings.from_env(e)
        assert s.email_accounts_path == _anchored(Path("/etc/assistant/email-accounts.yml"))
        assert s.email_accounts_explicit is False
    if os.name == "posix":
        assert Settings.from_env(env()).email_accounts_path == Path("/etc/assistant/email-accounts.yml")


def test_email_accounts_set_is_explicit_and_relative_is_anchored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Settings.from_env(env(ASSISTANT_EMAIL_ACCOUNTS="data/mail.yml"))
    assert s.email_accounts_path == BACKEND_DIR / "data" / "mail.yml"
    assert s.email_accounts_explicit is True
    s = Settings.from_env(env(ASSISTANT_EMAIL_ACCOUNTS=p("/x/mail.yml")))
    assert s.email_accounts_path == Path(p("/x/mail.yml"))


def test_email_accounts_dataclass_default_means_disabled(tmp_path):
    s = Settings(db_path=tmp_path / "a.db", rules_dir=tmp_path / "r", tailscale_logins=("a@x.com",))
    assert s.email_accounts_path is None
    assert s.email_accounts_explicit is False


# --- calendar file (specs/calendar/prd.md "Configuration") --------------------------------------------


def test_calendar_config_default_path_is_not_explicit():
    from app.config import _anchored

    for e in (env(), env(ASSISTANT_CALENDAR_CONFIG=""), env(ASSISTANT_CALENDAR_CONFIG="   ")):
        s = Settings.from_env(e)
        assert s.calendar_config_path == _anchored(Path("/etc/assistant/calendar.yml"))
        assert s.calendar_config_explicit is False
    if os.name == "posix":
        assert Settings.from_env(env()).calendar_config_path == Path("/etc/assistant/calendar.yml")


def test_calendar_config_set_is_explicit_and_relative_is_anchored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Settings.from_env(env(ASSISTANT_CALENDAR_CONFIG="data/cal.yml"))
    assert s.calendar_config_path == BACKEND_DIR / "data" / "cal.yml"
    assert s.calendar_config_explicit is True
    s = Settings.from_env(env(ASSISTANT_CALENDAR_CONFIG=p("/x/cal.yml")))
    assert s.calendar_config_path == Path(p("/x/cal.yml"))


def test_calendar_config_dataclass_default_means_disabled(tmp_path):
    s = Settings(db_path=tmp_path / "a.db", rules_dir=tmp_path / "r", tailscale_logins=("a@x.com",))
    assert s.calendar_config_path is None
    assert s.calendar_config_explicit is False


# --- search config and search.db (specs/local-search/prd.md "Configuration") ----------------------------


def test_search_config_default_path_is_not_explicit():
    from app.config import DEFAULT_SEARCH_CONFIG, _anchored

    assert DEFAULT_SEARCH_CONFIG == "/etc/assistant/search.yml"
    for e in (env(), env(ASSISTANT_SEARCH_CONFIG=""), env(ASSISTANT_SEARCH_CONFIG="   ")):
        s = Settings.from_env(e)
        assert s.search_config_path == _anchored(Path("/etc/assistant/search.yml"))
        assert s.search_config_explicit is False
    if os.name == "posix":
        assert Settings.from_env(env()).search_config_path == Path("/etc/assistant/search.yml")


def test_search_config_set_is_explicit_and_relative_is_anchored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Settings.from_env(env(ASSISTANT_SEARCH_CONFIG="data/s.yml"))
    assert s.search_config_path == BACKEND_DIR / "data" / "s.yml"
    assert s.search_config_explicit is True
    s = Settings.from_env(env(ASSISTANT_SEARCH_CONFIG=p("/x/s.yml")))
    assert s.search_config_path == Path(p("/x/s.yml"))


def test_search_dataclass_defaults(tmp_path):
    s = Settings(db_path=tmp_path / "a.db", rules_dir=tmp_path / "r", tailscale_logins=("a@x.com",))
    assert s.search_config_path is None
    assert s.search_config_explicit is False
    assert s.search_db_path == tmp_path / "search.db"


def test_search_db_defaults_next_to_the_main_db():
    s = Settings.from_env(env(ASSISTANT_DB_PATH=p("/var/lib/assistant/assistant.db")))
    assert s.search_db_path == Path(p("/var/lib/assistant/search.db"))
    s = Settings.from_env(
        env(ASSISTANT_DB_PATH=p("/var/lib/assistant/assistant.db"), ASSISTANT_SEARCH_DB="  ")
    )
    assert s.search_db_path == Path(p("/var/lib/assistant/search.db"))


def test_search_db_explicit_and_relative_is_anchored():
    s = Settings.from_env(env(ASSISTANT_SEARCH_DB=p("/x/idx.db")))
    assert s.search_db_path == Path(p("/x/idx.db"))
    s = Settings.from_env(env(ASSISTANT_SEARCH_DB="data/idx.db"))
    assert s.search_db_path == BACKEND_DIR / "data" / "idx.db"


def test_search_db_equal_to_the_main_db_is_refused(tmp_path):
    with pytest.raises(ValueError, match="ASSISTANT_SEARCH_DB"):
        Settings.from_env(env(ASSISTANT_DB_PATH=p("/x/a.db"), ASSISTANT_SEARCH_DB=p("/x/a.db")))
    with pytest.raises(ValueError, match="ASSISTANT_SEARCH_DB"):
        Settings.from_env(env(ASSISTANT_DB_PATH=p("/x/a.db"), ASSISTANT_SEARCH_DB=p("/x/sub/../a.db")))
