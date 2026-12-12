"""normalize / sync_window / local_midnight (specs/calendar/prd2.md section 3)."""

import datetime as dt

import pytest

from app.agenda import model
from app.agenda.model import CalendarEvent, local_midnight, normalize, sync_window
from tests.agenda_fixtures import google_item

UTC = dt.UTC


def _utc(*a):
    return dt.datetime(*a, tzinfo=UTC)


def test_timed_event_offset_to_utc():
    ev = normalize(google_item(), "primary")
    assert isinstance(ev, CalendarEvent)
    assert ev.calendar_id == "primary"
    assert ev.google_id == "evt1"
    assert ev.start == _utc(2026, 12, 10, 9)
    assert ev.end == _utc(2026, 12, 10, 10)
    assert ev.all_day is False
    assert ev.start_date is None and ev.end_date is None
    assert ev.title == "Reunion" and ev.location == "Oficina"
    assert ev.transparent is False
    assert ev.organizer == "boss@example.com"
    assert ev.html_link == "https://www.google.com/calendar/event?eid=abc"


def test_zero_length_timed_event_kept():
    t = {"dateTime": "2026-12-10T10:00:00+01:00"}
    ev = normalize(google_item(start=t, end=t), "c")
    assert ev is not None and ev.start == ev.end


def test_all_day_two_days():
    ev = normalize(google_item(start={"date": "2026-12-24"}, end={"date": "2026-12-26"}), "c")
    assert ev.all_day is True
    assert ev.start == _utc(2026, 12, 23, 23)
    assert ev.end == _utc(2026, 12, 25, 23)
    assert ev.start_date == dt.date(2026, 12, 24)
    assert ev.end_date == dt.date(2026, 12, 26)


@pytest.mark.parametrize("end", [None, {"date": "2026-12-24"}, {"date": "2026-12-20"}])
def test_all_day_missing_or_bad_end_is_one_day(end):
    item = google_item(start={"date": "2026-12-24"})
    if end is None:
        del item["end"]
    else:
        item["end"] = end
    ev = normalize(item, "c")
    assert ev.end_date == dt.date(2026, 12, 25)
    assert ev.end == _utc(2026, 12, 24, 23)


def _decl(who_self, status):
    return [{"email": "me@example.com", "self": who_self, "responseStatus": status}]


@pytest.mark.parametrize(
    "item",
    [
        google_item(status="cancelled"),
        google_item(attendees=_decl(True, "declined")),
        google_item(eventType="workingLocation"),
        {k: v for k, v in google_item().items() if k != "id"},
        google_item(id=5),
        google_item(
            start={"dateTime": "2026-12-10T11:00:00+01:00"}, end={"dateTime": "2026-12-10T10:00:00+01:00"}
        ),
        google_item(start={}, end={}),
        google_item(start={"dateTime": "garbage"}),
        google_item(start={"date": "nope"}, end={"date": "2026-12-01"}),
        None,
        "text",
        [1],
        google_item(start={"dateTime": "2026-12-10T10:00:00"}),  # no offset
    ],
)
def test_skipped(item):
    assert normalize(item, "c") is None


@pytest.mark.parametrize(
    "who_self,status", [(False, "declined"), (True, "accepted"), (True, "tentative"), (True, "needsAction")]
)
def test_kept(who_self, status):
    assert normalize(google_item(attendees=_decl(who_self, status)), "c") is not None


def test_attendees_and_organizer():
    item = google_item(
        attendees=[
            {"email": " Ana@Example.com "},
            {"email": "me@example.com", "self": True, "responseStatus": "accepted"},
            {"email": "sala-2@resource.calendar.google.com", "resource": True},
            {"email": "ana@example.com"},
            {"email": ""},
        ],
        organizer={"email": "Me@Example.com", "self": True},
    )
    ev = normalize(item, "c")
    assert ev.attendees == ("ana@example.com",)
    assert ev.organizer == ""


def test_attendees_capped_and_organizer_absent():
    item = google_item(attendees=[{"email": f"p{i}@x.com"} for i in range(80)])
    del item["organizer"]
    ev = normalize(item, "c")
    assert len(ev.attendees) == model.ATTENDEES_MAX
    assert ev.organizer == ""


def test_title_cut_and_cleaned():
    ev = normalize(google_item(summary="x" * 400, location="  a\nb\x00c  "), "c")
    assert len(ev.title) == 300 and ev.title.endswith("…")
    assert ev.location == "a b c"
    assert normalize(google_item(summary=None), "c").title == ""
    assert normalize({**google_item(), "summary": 7}, "c").title == ""


@pytest.mark.parametrize(
    "link,ok",
    [
        ("javascript:x", False),
        ("http://x.com", False),
        (None, False),
        (5, False),
        ("https://x.com/" + "a" * 1000, False),
        ("https://x.com/a", True),
    ],
)
def test_html_link(link, ok):
    ev = normalize(google_item(htmlLink=link), "c")
    assert (ev.html_link == link) if ok else (ev.html_link is None)


def test_transparent():
    assert normalize(google_item(transparency="transparent"), "c").transparent is True
    assert normalize(google_item(transparency="opaque"), "c").transparent is False


def test_local_midnight_cest_and_cet():
    assert local_midnight(dt.date(2026, 7, 1)) == _utc(2026, 6, 30, 22)
    assert local_midnight(dt.date(2026, 12, 1)) == _utc(2026, 11, 30, 23)
    assert local_midnight(dt.date(2026, 12, 1)).tzinfo is not None


def test_sync_window_across_spring_dst():
    start, end = sync_window(dt.datetime(2026, 3, 15, 10, 0, tzinfo=model.MADRID))
    assert start == _utc(2026, 3, 14, 23)
    assert end == _utc(2026, 4, 13, 22)
    assert end - start == dt.timedelta(days=30) - dt.timedelta(hours=1)


def test_sync_window_uses_local_date_near_midnight():
    # 23:30 UTC on Dec 9 is already Dec 10 in Madrid
    start, _ = sync_window(_utc(2026, 12, 9, 23, 30))
    assert start == _utc(2026, 12, 9, 23)
