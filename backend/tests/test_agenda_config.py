"""Calendar file loader (specs/calendar/prd.md "Configuration")."""

import dataclasses
import datetime as dt
import logging
import pathlib
import re
from pathlib import Path

import pytest

from app.agenda.config import (
    DAYS,
    CalendarConfig,
    format_ranges,
    load_calendar_config,
    parse_ranges,
)
from app.main import create_app

CID = "1234567890-cidXYZ.apps.googleusercontent.com"
CSEC = "GOCSPX-csecQQQ-77"
RTOK = "1//0g-rtokWWW-99"

FULL = f"""\
# comment
client_id: "{CID}"
client_secret: "{CSEC}"
refresh_token: "{RTOK}"
calendar_ids: [primary]
working_hours:
  mon: "09:00-14:00, 15:00-18:00"
  tue: ["09:00-14:00", "15:00-18:00"]
  wed: "09:00-14:00, 15:00-18:00"
  thu: "09:00-14:00, 15:00-18:00"
  fri: "09:00-15:00"
  sat: ""
min_free_minutes: 30
sync_minutes: 10
"""

MONDAY = dt.date(2026, 12, 14)


def write(tmp_path, text, name="calendar.yml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def cfg_text(extra="", hours='  mon: "09:00-10:00"\n', **over) -> str:
    base = {"client_id": CID, "client_secret": CSEC, "refresh_token": RTOK}
    base.update(over)
    head = "".join(f"{k}: {v}\n" for k, v in base.items() if v is not None)
    return head + extra + "working_hours:\n" + hours


def load(tmp_path, text, **kw):
    return load_calendar_config(write(tmp_path, text), **kw)


def test_full_example_loads(tmp_path):
    c = load(tmp_path, FULL)
    assert isinstance(c, CalendarConfig)
    assert c.client_id == CID and c.client_secret == CSEC and c.refresh_token == RTOK
    assert c.calendar_ids == ("primary",)
    assert c.min_free_minutes == 30 and c.sync_minutes == 10
    assert set(c.working_hours) == set(DAYS)
    assert c.hours_for(MONDAY) == ((540, 840), (900, 1080))
    assert c.hours_for(MONDAY + dt.timedelta(days=5)) == ()  # Saturday
    assert c.hours_for(MONDAY + dt.timedelta(days=6)) == ()  # Sunday
    assert c.hours_for(MONDAY + dt.timedelta(days=1)) == ((540, 840), (900, 1080))


def test_defaults(tmp_path):
    c = load(tmp_path, cfg_text())
    assert c.calendar_ids == ("primary",)
    assert c.min_free_minutes == 30 and c.sync_minutes == 10


def test_disabled_cases(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    assert load_calendar_config(None) is None
    assert load_calendar_config(tmp_path / "missing.yml") is None
    assert load(tmp_path, "") is None
    assert load(tmp_path, "# only comments\n# more\n") is None
    assert "calendar disabled" in caplog.text


def test_shipped_example_file_disables_calendar():
    example = Path(__file__).resolve().parents[2] / "deploy" / "calendar.yml.example"
    assert load_calendar_config(example, explicit=True) is None


def test_shipped_example_loads_once_uncommented(tmp_path):
    example = Path(__file__).resolve().parents[2] / "deploy" / "calendar.yml.example"
    lines = []
    for line in example.read_text(encoding="utf-8").splitlines():
        body = line[2:] if line.startswith("# ") else None
        # key lines (top level or indented under working_hours) lose their "# " prefix; prose stays commented
        is_key = body is not None and re.match(r"\s*[a-z_]+:", body) and "Guía" not in body
        if is_key:
            lines.append(body)
        else:
            lines.append(line)
    cfg = load(tmp_path, "\n".join(lines) + "\n", explicit=True)
    assert isinstance(cfg, CalendarConfig)
    assert cfg.calendar_ids == ("primary",) and cfg.sync_minutes == 10


@pytest.mark.parametrize(
    ("text", "key"),
    [
        (cfg_text(extra="bogus: 1\n"), "bogus"),
        (cfg_text(refresh_token=None), "refresh_token"),
        (cfg_text(client_id=None), "client_id"),
        (cfg_text(client_secret='""'), "client_secret"),
        (cfg_text(client_id='"a b"'), "client_id"),
        (cfg_text(client_id="123"), "client_id"),
        (cfg_text(extra="calendar_ids: []\n"), "calendar_ids"),
        (cfg_text(extra="calendar_ids: [" + ", ".join(f"c{i}" for i in range(11)) + "]\n"), "calendar_ids"),
        (cfg_text(extra="calendar_ids: [a, a]\n"), "calendar_ids"),
        (cfg_text(extra="calendar_ids: ['']\n"), "calendar_ids"),
        (cfg_text(extra="calendar_ids: [" + "x" * 257 + "]\n"), "calendar_ids"),
        (cfg_text(extra="calendar_ids: primary\n"), "calendar_ids"),
        (cfg_text(hours='  moon: "09:00-10:00"\n'), "working_hours.moon"),
        (cfg_text(hours='  mon: "09:00-08:00"\n'), "working_hours.mon"),
        (cfg_text(hours='  mon: "9-14"\n'), "working_hours.mon"),
        (cfg_text(hours='  mon: "10:00-12:00, 11:00-13:00"\n'), "working_hours.mon"),
        (cfg_text(hours='  mon: "25:00-26:00"\n'), "working_hours.mon"),
        (cfg_text(hours='  mon: "09:60-10:00"\n'), "working_hours.mon"),
        (cfg_text(hours='  mon: "09:00-24:01"\n'), "working_hours.mon"),
        (cfg_text(hours="  mon: 5\n"), "working_hours.mon"),
        ("client_id: a\nclient_secret: b\nrefresh_token: c\nworking_hours: [1]\n", "working_hours"),
        (cfg_text(extra="sync_minutes: 4\n"), "sync_minutes"),
        (cfg_text(extra="sync_minutes: 16\n"), "sync_minutes"),
        (cfg_text(extra="min_free_minutes: true\n"), "min_free_minutes"),
        (cfg_text(extra="min_free_minutes: 4\n"), "min_free_minutes"),
        (cfg_text(extra="min_free_minutes: 481\n"), "min_free_minutes"),
        (cfg_text(extra="sync_minutes: true\n"), "sync_minutes"),
        ("- a\n- b\n", "mapping"),
        ("client_id: a\nclient_id: b\n", "invalid YAML"),
    ],
)
def test_invalid_files_name_file_and_key_and_leak_no_secret(tmp_path, text, key):
    path = write(tmp_path, text)
    with pytest.raises(ValueError) as exc:
        load_calendar_config(path)
    msg = str(exc.value)
    assert str(path) in msg
    assert key in msg
    for secret in (CID, CSEC, RTOK):
        assert secret not in msg


def test_no_working_hours_key_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="working_hours"):
        load(tmp_path, f"client_id: {CID}\nclient_secret: {CSEC}\nrefresh_token: {RTOK}\n")


def test_edge_cases_are_accepted(tmp_path):
    c = load(tmp_path, cfg_text(hours='  mon: "09:00-14:00, 14:00-18:00"\n  tue: "08:00-24:00"\n'))
    assert c.working_hours["mon"] == ((540, 840), (840, 1080))
    assert c.working_hours["tue"] == ((480, 1440),)
    assert c.working_hours["wed"] == ()


def test_all_days_empty_is_valid(tmp_path):
    c = load(tmp_path, cfg_text(hours="  mon:\n  tue: ''\n  wed: []\n"))
    assert all(c.working_hours[d] == () for d in DAYS)


def test_ten_calendar_ids_are_accepted(tmp_path):
    ids = ", ".join(f"c{i}" for i in range(10))
    assert len(load(tmp_path, cfg_text(extra=f"calendar_ids: [{ids}]\n")).calendar_ids) == 10


def test_repr_hides_secrets(tmp_path):
    c = load(tmp_path, FULL)
    text = repr(c) + str(c)
    for secret in (CID, CSEC, RTOK):
        assert secret not in text


def test_yaml_syntax_error_on_the_refresh_token_line_leaks_nothing(tmp_path):
    text = f'client_id: "{CID}"\nclient_secret: "{CSEC}"\nrefresh_token: "{RTOK}\nworking_hours: {{}}\n'
    path = write(tmp_path, text)
    with pytest.raises(ValueError) as exc:
        load_calendar_config(path)
    assert "line" in str(exc.value) and str(path) in str(exc.value)
    assert exc.value.__cause__ is None
    assert not exc.value.__suppress_context__ or exc.value.__cause__ is None
    for secret in (CID, CSEC, RTOK):
        assert secret not in str(exc.value)


# --- parse_ranges / format_ranges --------------------------------------------------------------------


def test_parse_ranges():
    assert parse_ranges(None) == ()
    assert parse_ranges("") == ()
    assert parse_ranges("15:00-18:00, 09:00-14:00") == ((540, 840), (900, 1080))
    assert parse_ranges(["09:00-14:00", "15:00-18:00"]) == ((540, 840), (900, 1080))
    assert parse_ranges("00:00-24:00") == ((0, 1440),)
    assert parse_ranges("09:00-10:00,") == ((540, 600),)


@pytest.mark.parametrize("bad", ["9-14", "09:00-08:00", "09:00-09:00", "10:00-12:00, 11:00-13:00", "x", [1]])
def test_parse_ranges_rejects(bad):
    with pytest.raises(ValueError):
        parse_ranges(bad)


def test_format_ranges():
    assert format_ranges(((540, 840),)) == ["09:00-14:00"]
    assert format_ranges(((540, 840), (900, 1440))) == ["09:00-14:00", "15:00-24:00"]
    assert format_ranges(()) == []


# --- unreadable file ---------------------------------------------------------------------------------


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
def test_unreadable_default_path_disables_calendar_with_a_warning(tmp_path, monkeypatch, caplog, deny):
    path = write(tmp_path, FULL)
    deny(monkeypatch, path)
    assert load_calendar_config(path, explicit=False) is None
    assert "re-run deploy/setup_assistant.sh" in caplog.text
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("deny", DENIERS)
def test_unreadable_explicit_path_is_a_value_error(tmp_path, monkeypatch, deny):
    path = write(tmp_path, FULL)
    deny(monkeypatch, path)
    with pytest.raises(ValueError) as exc:
        load_calendar_config(path, explicit=True)
    assert str(path) in str(exc.value)
    assert "root:assistant" in str(exc.value)


# --- create_app wiring -------------------------------------------------------------------------------


def test_create_app_stores_the_config(settings):
    path = write(settings.db_path.parent, FULL)
    app = create_app(dataclasses.replace(settings, calendar_config_path=path))
    assert app.state.calendar_config.client_id == CID


def test_create_app_without_a_calendar_file_stores_none(settings):
    assert create_app(settings).state.calendar_config is None


def test_create_app_raises_on_an_invalid_file(settings):
    path = write(settings.db_path.parent, cfg_text(extra="sync_minutes: 4\n"))
    with pytest.raises(ValueError, match="sync_minutes"):
        create_app(dataclasses.replace(settings, calendar_config_path=path))


@pytest.mark.parametrize("deny", DENIERS)
def test_create_app_with_an_unreadable_explicit_file_raises(settings, monkeypatch, deny):
    path = write(settings.db_path.parent, FULL)
    deny(monkeypatch, path)
    s = dataclasses.replace(settings, calendar_config_path=path, calendar_config_explicit=True)
    with pytest.raises(ValueError, match="root:assistant"):
        create_app(s)
