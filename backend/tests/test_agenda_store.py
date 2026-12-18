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
    assert replace(conn, "primary", [a, b, c]) is True
    first = rows(conn)
    later = NOW + dt.timedelta(minutes=10)
    a2 = ev("a", at(10))
    assert replace(conn, "primary", [a2, c], now=later) is True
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


# ---- prd3 helpers -----------------------------------------------------------------------------------

D = dt.date(2026, 12, 14)
MID = dt.datetime(2026, 12, 13, 23, 0, tzinfo=dt.UTC)  # local midnight of D (CET)


def h(hours, minutes=0):
    return MID + dt.timedelta(hours=hours, minutes=minutes)


def test_day_view_overlap_ordering_and_all_day(conn):
    replace(
        conn,
        "primary",
        [
            ev("late", h(15), title="B"),
            ev("early", h(9), title="Z"),
            ev("same", h(9), title="A"),
            ev("before", h(-3), hours=2),  # ends at the day start: excluded
            ev("across", h(-1), hours=3),  # starts the day before, ends inside
            ev("after", h(24)),  # starts at the next midnight: excluded
            ev("zero", h(0), hours=0),
            ev("allday", h(0), hours=24, all_day=True, start_date=D, end_date=D + dt.timedelta(days=1)),
        ],
    )
    view = store.day_view(conn, ["primary"], D)
    assert [i.google_id for i in view.timed] == ["across", "zero", "same", "early", "late"]
    assert [i.google_id for i in view.all_day] == ["allday"]
    assert view.all_day[0].start_date == D
    assert view.timed[0].attendees == ("a@x.com",)
    assert view.timed[0].start.tzinfo is not None


def test_day_view_keeps_a_google_id_once_in_config_order(conn):
    replace(conn, "work", [ev("dup", h(9), cal="work", title="from work")])
    replace(conn, "primary", [ev("dup", h(9), title="from primary")])
    assert [i.title for i in store.day_view(conn, ["primary", "work"], D).timed] == ["from primary"]
    assert [i.title for i in store.day_view(conn, ["work", "primary"], D).timed] == ["from work"]
    assert store.day_view(conn, ["other"], D).timed == ()


def test_upcoming_timed_filters_and_orders(conn):
    now = h(9)
    replace(
        conn,
        "primary",
        [
            ev("b", h(11)),
            ev("a", h(10)),
            ev("past", h(8)),
            ev("now", now),  # start == now: excluded
            ev("free", h(10), transparent=True),
            ev("day", h(10), all_day=True, start_date=D, end_date=D + dt.timedelta(days=1)),
            ev("far", h(20)),
        ],
    )
    got = store.upcoming_timed(conn, ["primary"], now, h(12))
    assert [i.google_id for i in got] == ["a", "b"]


def test_upcoming_timed_dedupes_google_id_across_calendars(conn):
    replace(conn, "primary", [ev("x", h(10))])
    replace(conn, "work", [ev("x", h(10), cal="work")])
    assert len(store.upcoming_timed(conn, ["primary", "work"], h(9), h(12))) == 1


def test_upcoming_query_plan_uses_start_index_without_sort(conn):
    p = " | ".join(
        r["detail"]
        for r in conn.execute(
            "EXPLAIN QUERY PLAN " + store.UPCOMING_SQL, {"now": "a", "horizon": "b", "ids": '["primary"]'}
        )
    )
    assert "ix_events_start" in p
    assert "TEMP B-TREE" not in p


def test_mark_and_unmark_notified(conn):
    with db.transaction(conn):
        assert store.mark_notified(conn, "g", h(10), 10, NOW) is True
        assert store.mark_notified(conn, "g", h(10), 10, NOW) is False
        assert store.mark_notified(conn, "g", h(10), 30, NOW) is True
        assert store.mark_notified(conn, "g", h(11), 10, NOW) is True
    with db.transaction(conn):
        store.unmark_notified(conn, "g", h(10), 10)
    assert conn.execute("SELECT COUNT(*) FROM calendar_notified").fetchone()[0] == 2
    with db.transaction(conn):
        assert store.mark_notified(conn, "g", h(10), 10, NOW) is True


def _next_uid(conn):
    return conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM emails").fetchone()[0]


def mail(conn, addr="ana@x.com", subject="hola", received="2026-12-12T10:00:00Z", level="normal", **over):
    row = dict(
        account="a", uidvalidity=1, uid=_next_uid(conn),
        from_addr=addr, from_name=over.pop("from_name", ""), subject=subject, level=level,
        reason="default", received_at=received, ingested_at=received,
    )  # fmt: skip
    row.update(over)
    cols = ", ".join(row)
    cur = conn.execute(
        f"INSERT INTO emails ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())
    )
    return cur.lastrowid


EMAIL_NOW = dt.datetime(2026, 12, 14, 10, 0, tzinfo=dt.UTC)


def test_emails_from_filters_and_orders(conn):
    ok_old = mail(conn, received="2026-12-10T10:00:00Z")
    ok_new = mail(conn, received="2026-12-12T10:00:00Z")
    mail(conn, level="noise")
    mail(conn, duplicate_of=ok_old)
    mail(conn, received="2026-11-01T10:00:00Z")  # too old
    mail(conn, addr="other@x.com")
    since = EMAIL_NOW - dt.timedelta(days=14)
    got = store.emails_from(conn, ["ana@x.com"], since, 10)
    assert [c.email_id for c in got] == [ok_new, ok_old]
    assert got[0].from_addr == "ana@x.com"
    assert store.emails_from(conn, [], since, 10) == []
    assert len(store.emails_from(conn, ["ana@x.com"], since, 1)) == 1


def test_recent_emails_excludes_noise_duplicates_and_old(conn):
    a = mail(conn, addr="p@x.com")
    mail(conn, level="noise")
    mail(conn, duplicate_of=a)
    mail(conn, received="2026-11-01T10:00:00Z")
    got = store.recent_emails(conn, EMAIL_NOW - dt.timedelta(days=14))
    assert [c.email_id for c in got] == [a]


def test_recent_emails_query_plan_uses_received_at_index(conn):
    p = " | ".join(
        r["detail"]
        for r in conn.execute(
            "EXPLAIN QUERY PLAN " + store.RECENT_EMAILS_SQL, {"since": "2026-12-01T00:00:00Z", "limit": 500}
        )
    )
    assert "ix_emails_received_at" in p


def test_related_for_ranks_address_before_title_words(conn):
    by_addr = mail(conn, addr="ana@x.com", subject="nada", received="2026-12-11T10:00:00Z")
    by_org = mail(conn, addr="boss@x.com", subject="otra", received="2026-12-12T10:00:00Z")
    by_word = mail(
        conn, addr="z@x.com", subject="Revisión trimestral cifras", received="2026-12-13T10:00:00Z"
    )
    mail(conn, addr="z@x.com", subject="trimestral", received="2026-11-01T10:00:00Z")
    got = store.related_for(conn, ["ana@x.com"], "boss@x.com", "Revisión trimestral", EMAIL_NOW)
    assert [c.email_id for c in got] == [by_org, by_addr, by_word]


def test_related_for_skips_the_recent_scan_when_address_matches_fill_the_list(conn, monkeypatch):
    for i in range(store.RELATED_MAX):
        mail(conn, subject=f"hola {i}")

    def boom(*a, **k):
        raise AssertionError("recent_emails must not run")

    monkeypatch.setattr(store, "recent_emails", boom)
    got = store.related_for(conn, ["ana@x.com"], "", "Revisión trimestral", EMAIL_NOW)
    assert len(got) == store.RELATED_MAX


def test_related_for_without_emails_is_empty(conn):
    assert store.related_for(conn, ["ana@x.com"], "", "Revisión trimestral", EMAIL_NOW) == []


def test_pending_vip(conn):
    since = EMAIL_NOW - dt.timedelta(days=2)
    ok = mail(conn, level="vip", received="2026-12-13T10:00:00Z", from_name="Ana García", subject="s1")
    mail(conn, level="vip", received="2026-12-13T11:00:00Z", archived_at="2026-12-13T12:00:00Z")
    mail(conn, level="vip", received="2026-12-11T09:00:00Z")  # 3 days ago
    mail(conn, level="normal", received="2026-12-13T10:00:00Z")
    mail(conn, level="vip", received="2026-12-13T09:00:00Z", duplicate_of=ok)
    got = store.pending_vip(conn, since)
    assert got.count == 1
    assert got.items == (("Ana García", "s1"),)


def test_pending_vip_caps_items_and_falls_back_to_address(conn):
    for i in range(7):
        mail(conn, level="vip", received=f"2026-12-13T0{i}:00:00Z", addr=f"v{i}@x.com", subject=f"s{i}")
    got = store.pending_vip(conn, EMAIL_NOW - dt.timedelta(days=2))
    assert got.count == 7
    assert len(got.items) == 5
    assert got.items[0] == ("v6@x.com", "s6")


# ---- next_meeting ----------------------------------------------------------------------------------


def test_next_meeting_is_the_first_timed_event_after_now_before_madrid_midnight(conn):
    replace(
        conn,
        "primary",
        [
            ev("later", h(14)),
            ev("soon", h(10)),
            ev("running", h(8), hours=3),  # in progress at 9:00: not "next"
            ev("free", h(9, 30), transparent=True),
            ev("day", h(10), all_day=True, start_date=D, end_date=D + dt.timedelta(days=1)),
            ev("tomorrow", h(24)),  # exactly the next Madrid midnight: excluded
        ],
    )
    item, related = store.next_meeting(conn, ["primary"], h(9))
    assert item.google_id == "soon" and related == []
    assert store.next_meeting(conn, ["primary"], h(11))[0].google_id == "later"
    assert store.next_meeting(conn, ["primary"], h(15)) == (None, [])


def test_next_meeting_returns_the_related_emails(conn):
    replace(conn, "primary", [ev("soon", h(10), attendees=("ana@x.com",))])
    mail(conn, addr="ana@x.com", subject="cifras", received="2026-12-12T10:00:00Z")
    item, related = store.next_meeting(conn, ["primary"], h(9))
    assert [r.subject for r in related] == ["cifras"]
    assert related == store.related_for(conn, item.attendees, item.organizer, item.title, h(9))


def test_identical_resync_reports_no_change_but_refreshes_synced_at(conn):
    events = [ev("a", at(9)), ev("b", at(10))]
    assert replace(conn, "primary", events) is True
    later = NOW + dt.timedelta(minutes=10)
    assert replace(conn, "primary", events, now=later) is False
    assert {r["synced_at"] for r in rows(conn).values()} == {"2026-12-09T07:10:00Z"}
    assert replace(conn, "primary", [events[0]], now=later) is True  # b deleted
    assert replace(conn, "primary", [ev("a", at(9), title="new")], now=later) is True
