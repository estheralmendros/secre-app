"""Accounts file loader (specs/email-triage/prd.md "Accounts file")."""

import dataclasses
import logging
import os
import pathlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.mail.accounts import EmailAccount, is_forbidden_folder, load_accounts
from app.main import create_app
from tests.conftest import LOGIN

SECRET = "zq9-SECRET-pw-7x"

GOOD = f"""\
# comment
accounts:
  - name: personal
    provider: gmail
    host: imap.gmail.com
    user: yo@gmail.com
    password: "abcd efgh {SECRET}"
  - name: icloud
    provider: imap
    host: imap.mail.me.com
    port: 993
    user: yo
    password: "{SECRET}"
    archive_folder: Archivo
  - name: other
    provider: imap
    host: mail.example.com
    port: 1993
    user: me
    password: "{SECRET}"
"""


def write(tmp_path, text, name="accounts.yml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def account_text(**over) -> str:
    base = {"name": "a", "provider": "imap", "host": "h.example.com", "user": "u", "password": SECRET}
    base.update(over)
    lines = [f"  - {k}: {v}" if i == 0 else f"    {k}: {v}" for i, (k, v) in enumerate(base.items())]
    return "accounts:\n" + "\n".join(lines) + "\n"


def test_loads_valid_accounts_with_defaults(tmp_path):
    accounts = load_accounts(write(tmp_path, GOOD))
    assert [a.name for a in accounts] == ["personal", "icloud", "other"]
    gm, ic, ot = accounts
    assert (gm.provider, gm.host, gm.port, gm.user, gm.archive_folder) == (
        "gmail",
        "imap.gmail.com",
        993,
        "yo@gmail.com",
        None,
    )
    assert gm.password == f"abcd efgh {SECRET}"  # inner spaces kept
    assert ic.archive_folder == "Archivo"
    assert (ot.port, ot.archive_folder) == (1993, "Archive")  # imap default
    assert isinstance(accounts, tuple)


def test_account_is_frozen_and_repr_hides_the_password(tmp_path):
    (a, *_) = load_accounts(write(tmp_path, GOOD))
    assert SECRET not in repr(a)
    assert SECRET not in str(a)
    with pytest.raises(dataclasses.FrozenInstanceError):
        a.name = "x"
    assert EmailAccount(name="a", provider="imap", host="h", user="u", password="p").port == 993


def test_missing_file_none_path_and_empty_list_disable_email(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    assert load_accounts(None) == ()
    missing = tmp_path / "nope.yml"
    assert load_accounts(missing) == ()
    assert f"email disabled: {missing} not found" in caplog.text
    assert load_accounts(write(tmp_path, "accounts: []\n")) == ()
    assert "email disabled" in caplog.text


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        (account_text(pasword="x"), "accounts[0] (a): unknown key 'pasword'"),
        (GOOD.replace("name: icloud", "name: personal"), "duplicate name 'personal'"),
        (account_text(name="Bad"), "accounts[0]: name"),
        (account_text(name="1abc"), "accounts[0]: name"),
        (account_text(name="a" * 33), "accounts[0]: name"),
        (account_text(provider="pop3"), "accounts[0] (a): provider"),
        (account_text(provider="gmail", archive_folder="Archive"), "(a): archive_folder"),
        (account_text(port=0), "(a): port"),
        (account_text(port=65536), "(a): port"),
        (account_text(port="'993'"), "(a): port"),
        (account_text(port="true"), "(a): port"),
        (account_text(host="https://imap.x.com"), "(a): host"),
        (account_text(host="imap.x.com/a"), "(a): host"),
        (account_text(host="'imap x.com'"), "(a): host"),
        (account_text(host="''"), "(a): host"),
        (account_text(user="''"), "(a): user"),
        (account_text(password="''"), "(a): password"),
        (account_text(password="123"), "(a): password"),
        (account_text(archive_folder="inbox"), "(a): archive_folder"),
        (account_text(archive_folder="Trash"), "(a): archive_folder"),
        (account_text(archive_folder="INBOX.Junk"), "(a): archive_folder"),
        (account_text(archive_folder="''"), "(a): archive_folder"),
        (account_text(archive_folder="Trash/"), "(a): archive_folder"),
        (account_text(archive_folder='"Arch\\x07ive"'), "(a): archive_folder"),
        (account_text(archive_folder='"Arch\\nive"'), "(a): archive_folder"),
        (account_text(archive_folder="A" * 201), "(a): archive_folder"),
        (account_text(name='"a\\n"'), "accounts[0]: name"),
        ("accounts: nope\n", "accounts must be a list"),
        ("accounts:\n  a: 1\n", "accounts must be a list"),
        ("accounts: [1]\n", "accounts[0]"),
        ("accounts: []\nextra: 1\n", "unknown key 'extra'"),
        ("- 1\n", "mapping"),
        ("", "mapping"),
        ("other: []\n", "accounts"),
        ("accounts:\n  - name: a\n", "missing"),
        ("accounts: []\naccounts: []\n", "line"),
    ],
)
def test_invalid_files_raise_value_error_naming_file_account_and_field(tmp_path, text, needle):
    path = write(tmp_path, text)
    with pytest.raises(ValueError) as exc:
        load_accounts(path)
    assert str(path) in str(exc.value)
    assert needle in str(exc.value)
    assert SECRET not in str(exc.value)


@pytest.mark.parametrize("key", ["user", "password"])
@pytest.mark.parametrize("bad", ["\\r", "\\n", "\\x00", "\\x1f", "\\x7f"])
def test_control_characters_in_user_or_password_are_refused_without_echoing_them(tmp_path, key, bad):
    text = account_text(**{key: f'"zq9-hidden{bad}tail"'})
    with pytest.raises(ValueError) as exc:
        load_accounts(write(tmp_path, text))
    msg = str(exc.value)
    assert f"(a): {key}" in msg and "control characters" in msg
    assert "zq9-hidden" not in msg and "tail" not in msg
    assert exc.value.__cause__ is None


def test_missing_required_key_names_the_key(tmp_path):
    text = "accounts:\n  - name: a\n    provider: imap\n    host: h\n    user: u\n"
    with pytest.raises(ValueError, match=r"accounts\[0\] \(a\): missing required key 'password'"):
        load_accounts(write(tmp_path, text))


def test_at_most_five_accounts(tmp_path):
    def acc(i):
        return f"  - name: a{i}\n    provider: imap\n    host: h\n    user: u\n    password: pw{i}\n"

    ok = write(tmp_path, "accounts:\n" + "".join(acc(i) for i in range(5)))
    assert len(load_accounts(ok)) == 5
    bad = write(tmp_path, "accounts:\n" + "".join(acc(i) for i in range(6)), "six.yml")
    with pytest.raises(ValueError, match="at most 5") as exc:
        load_accounts(bad)
    assert str(bad) in str(exc.value)


def test_yaml_syntax_error_has_line_and_column_but_never_the_password(tmp_path):
    text = f'accounts:\n  - name: a\n    password: "{SECRET} [unclosed\n    host: {{x\n'
    path = write(tmp_path, text)
    with pytest.raises(ValueError) as exc:
        load_accounts(path)
    msg = str(exc.value)
    assert str(path) in msg
    assert "line" in msg
    assert SECRET not in msg
    assert SECRET not in repr(exc.value)
    assert exc.value.__cause__ is None  # the parser error (it quotes the source) is not chained


def test_duplicate_key_error_never_leaks_the_value(tmp_path):
    text = f"accounts:\n  - name: a\n    password: {SECRET}\n    password: {SECRET}2\n"
    with pytest.raises(ValueError) as exc:
        load_accounts(write(tmp_path, text))
    assert SECRET not in str(exc.value)
    assert exc.value.__cause__ is None


def test_non_utf8_file_is_a_value_error(tmp_path):
    path = tmp_path / "a.yml"
    path.write_bytes(b"accounts: []\n# \xff\xfe\n")
    with pytest.raises(ValueError, match="UTF-8"):
        load_accounts(path)


@pytest.mark.parametrize(
    ("name", "forbidden"),
    [
        ("Trash", True),
        (" trash ", True),
        ("PAPELERA", True),
        ("Deleted", True),
        ("Deleted Messages", True),
        ("Deleted Items", True),
        ("Elementos eliminados", True),
        ("Bin", True),
        ("Junk", True),
        ("INBOX.Junk", True),
        ("INBOX/Trash", True),
        ("Trash/", True),
        ("Spam/", True),
        ("INBOX.Trash.", True),
        (" Junk / ", True),
        ("INBOX.Trash..", True),
        ("Archive/", False),
        ("/", False),
        ("Spam", True),
        ("Correo no deseado", True),
        ("Bulk Mail", True),
        ("[Gmail]/Trash", True),
        ("[gmail]/Spam", True),
        ("[Google Mail]/Whatever", True),
        ("[GOOGLE MAIL]/All Mail", True),
        ("Archive", False),
        ("Archivo", False),
        ("INBOX", False),
        ("Work/Trashcan", False),
        ("Binders", False),
        ("Receipts.2026", False),
        ("[Gmail]", False),
    ],
)
def test_is_forbidden_folder(name, forbidden):
    assert is_forbidden_folder(name) is forbidden


# --- unreadable file (default path vs explicit path) -----------------------------------------------


def _deny_stat(monkeypatch, target: Path):
    real = pathlib.Path.stat

    def stat(self, *a, **k):
        if self == target:
            raise PermissionError(13, "Permission denied")
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "stat", stat)


def _deny_open(monkeypatch, target: Path):
    real = pathlib.Path.open

    def open_(self, *a, **k):
        if self == target:
            raise PermissionError(13, "Permission denied")
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "open", open_)


DENIERS = [pytest.param(_deny_stat, id="stat"), pytest.param(_deny_open, id="open")]


@pytest.mark.parametrize("deny", DENIERS)
def test_unreadable_default_path_disables_email_with_a_warning(tmp_path, monkeypatch, caplog, deny):
    path = write(tmp_path, GOOD)
    deny(monkeypatch, path)
    assert load_accounts(path, explicit=False) == ()
    assert "re-run deploy/setup_assistant.sh" in caplog.text
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("deny", DENIERS)
def test_unreadable_explicit_path_is_a_value_error(tmp_path, monkeypatch, deny):
    path = write(tmp_path, GOOD)
    deny(monkeypatch, path)
    with pytest.raises(ValueError) as exc:
        load_accounts(path, explicit=True)
    assert str(path) in str(exc.value)
    assert "root:assistant" in str(exc.value)
    assert "640" in str(exc.value)


@pytest.mark.parametrize("deny", DENIERS)
@pytest.mark.parametrize("explicit", [False, True])
def test_create_app_with_an_unreadable_accounts_file(settings, monkeypatch, caplog, deny, explicit):
    path = write(settings.db_path.parent, GOOD)
    deny(monkeypatch, path)
    s = dataclasses.replace(settings, email_accounts_path=path, email_accounts_explicit=explicit)
    if explicit:
        with pytest.raises(ValueError, match="root:assistant"):
            create_app(s)
        return
    app = create_app(s)
    assert app.state.email_accounts == ()
    assert "re-run deploy/setup_assistant.sh" in caplog.text
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        assert c.get("/api/health").status_code == 200


def test_default_path_from_env_unreadable_keeps_the_service_healthy_with_email_off(
    tmp_path, monkeypatch, caplog
):
    """prd4 section 1: upgrade with the old 700 /etc/assistant; variable unset, default path unreadable."""
    s = Settings.from_env(
        {
            "ASSISTANT_DB_PATH": str(tmp_path / "assistant.db"),
            "ASSISTANT_RULES_DIR": str(tmp_path / "rules"),
            "ASSISTANT_TAILSCALE_LOGINS": LOGIN,
            "ASSISTANT_LOG_LEVEL": "WARNING",
        }
    )
    assert s.email_accounts_path.as_posix().endswith("/etc/assistant/email-accounts.yml")
    assert s.email_accounts_explicit is False
    _deny_stat(monkeypatch, s.email_accounts_path)  # both patched, as in prd.md: runs on Windows too
    _deny_open(monkeypatch, s.email_accounts_path)
    with caplog.at_level(logging.WARNING):
        app = create_app(s)
        with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
            assert c.get("/api/health").status_code == 200
            assert app.state.services["email"].enabled is False
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("re-run deploy/setup_assistant.sh" in r.getMessage() for r in warnings)


def test_shipped_example_file_disables_email():
    example = Path(__file__).resolve().parents[2] / "deploy" / "email-accounts.yml.example"
    assert load_accounts(example, explicit=True) == ()


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs real POSIX permissions and a non-root user",
)
def test_real_unsearchable_parent_dir_behaves_like_the_stat_patch(tmp_path, caplog):
    etc = tmp_path / "etc"
    etc.mkdir()
    path = write(etc, GOOD)
    etc.chmod(0o000)
    try:
        assert load_accounts(path, explicit=False) == ()
        assert "re-run deploy/setup_assistant.sh" in caplog.text
        with pytest.raises(ValueError, match="root:assistant"):
            load_accounts(path, explicit=True)
    finally:
        etc.chmod(0o700)


# --- create_app wiring ---------------------------------------------------------------------------


def test_create_app_stores_the_accounts_tuple(settings):
    path = write(settings.db_path.parent, GOOD)
    app = create_app(dataclasses.replace(settings, email_accounts_path=path))
    assert [a.name for a in app.state.email_accounts] == ["personal", "icloud", "other"]


def test_create_app_without_accounts_is_disabled(settings, app):
    assert app.state.email_accounts == ()


def test_create_app_raises_on_an_invalid_accounts_file(settings):
    path = write(settings.db_path.parent, account_text(port=0))
    with pytest.raises(ValueError, match="port"):
        create_app(dataclasses.replace(settings, email_accounts_path=path))
    assert not settings.db_path.exists()  # refused before the pool/db are created
