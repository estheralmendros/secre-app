"""replace_window / sync_states (specs/calendar/prd2.md section 4)."""

import datetime as dt
import json

import pytest

from app import db
from app.agenda import store
from app.agenda.model import CalendarEvent

NOW = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)
W0 = dt.datetime(2026, 12, 8, 23, 0, tzinfo=dt.UTC)
W1 = dt.datetime(2027, 1, 7, 23, 0, tzinfo=dt.UTC)


def ev(gid, start, hours=1, cal="primary", **over):
    kw = dict(
        calendar_id=cal,
        google_id=gid,
        title=gid.upper(),
        location="",
        start=start,
        end=start + dt.timedelta(hours=hours),
        all_day=False,
        start_date=None,
        end_date=None,
        transparent=False,
        attendees=("a@x.com",),
        organizer="",
        html_link=None,
    )
    kw.update(over)
    return CalendarEvent(**kw)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "a.db")
    db.migrate(c)
    yield c
    c.close()


def replace(conn, cal, events, now=NOW):
    with db.transaction(conn):
        return store.replace_window(conn, cal, events, W0, W1, now)


def rows(conn, cal="primary"):
    return {r["google_id"]: r for r in conn.execute("SELECT * FROM events WHERE calendar_id=?", (cal,))}


def at(h):
    return dt.datetime(2026, 12, 10, h, tzinfo=dt.UTC)


def test_resync_updates_in_place_and_deletes_missing(conn):
    a, b, c = ev("a", at(9)), ev("b", at(10)), ev("c", at(11))
    assert replace(conn, "primary", [a, b, c]) == 3
    first = rows(conn)
    later = NOW + dt.timedelta(minutes=10)
    a2 = ev("a", at(10))
    assert replace(conn, "primary", [a2, c], now=later) == 2
    second = rows(conn)
    assert set(second) == {"a", "c"}
    assert second["a"]["id"] == first["a"]["id"]
    assert second["a"]["start_utc"] == "2026-12-10T10:00:00Z"
    assert second["c"]["id"] == first["c"]["id"]
    assert second["c"]["synced_at"] == "2026-12-09T07:10:00Z"
    assert second["c"]["start_utc"] == first["c"]["start_utc"]
    assert json.loads(second["a"]["attendees"]) == ["a@x.com"]


def test_past_rows_and_other_calendars_untouched(conn):
    past = ev("old", dt.datetime(2026, 12, 7, 9, tzinfo=dt.UTC))
    other = ev("x", at(9), cal="work")
    replace(conn, "primary", [past])
    replace(conn, "work", [other])
    replace(conn, "primary", [])
    assert set(rows(conn)) == {"old"}
    assert set(rows(conn, "work")) == {"x"}


def test_overlapping_row_is_replaced_not_duplicated(conn):
    straddle = ev("s", dt.datetime(2026, 12, 8, 20, tzinfo=dt.UTC), hours=5)  # ends inside the window
    replace(conn, "primary", [straddle])
    replace(conn, "primary", [straddle])
    assert len(rows(conn)) == 1
    replace(conn, "primary", [])
    assert rows(conn) == {}


def test_same_google_id_in_two_calendars(conn):
    replace(conn, "primary", [ev("a", at(9))])
    replace(conn, "work", [ev("a", at(9), cal="work")])
    assert len(rows(conn)) == 1 and len(rows(conn, "work")) == 1


def test_all_day_columns(conn):
    d = dt.date(2026, 12, 24)
    e = ev(
        "d",
        dt.datetime(2026, 12, 23, 23, tzinfo=dt.UTC),
        hours=24,
        all_day=True,
        start_date=d,
        end_date=dt.date(2026, 12, 25),
        transparent=True,
    )
    replace(conn, "primary", [e])
    r = rows(conn)["d"]
    assert (r["all_day"], r["start_date"], r["end_date"], r["transparent"]) == (
        1,
        "2026-12-24",
        "2026-12-25",
        1,
    )


def test_sync_states(conn):
    assert store.sync_states(conn) == {}
    replace(conn, "primary", [ev("a", at(9)), ev("b", at(10))])
    replace(conn, "work", [])
    assert store.sync_states(conn) == {
        "primary": ("2026-12-09T07:00:00Z", 2),
        "work": ("2026-12-09T07:00:00Z", 0),
    }
    replace(conn, "primary", [ev("a", at(9))], now=NOW + dt.timedelta(minutes=5))
    assert store.sync_states(conn)["primary"] == ("2026-12-09T07:05:00Z", 1)
