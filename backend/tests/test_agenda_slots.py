"""Free slots (specs/calendar/prd3.md section 1). Pure."""

import datetime as dt

import pytest

from app.agenda import slots as sl
from app.agenda.config import CalendarConfig
from app.agenda.store import DayItem, DayView
from app.timeutil import MADRID

D = dt.date(2026, 12, 14)  # Monday, CET (UTC+1)
HOURS = ((9 * 60, 14 * 60), (15 * 60, 18 * 60))


def at(h, m=0, s=0, day=D):
    return dt.datetime(day.year, day.month, day.day, h, m, s, tzinfo=MADRID).astimezone(dt.UTC)


def busy(*pairs):
    return [(at(*a), at(*b)) for a, b in pairs]


def text(slots, day=D):
    return [f"{sl.local_hhmm(s.start, day)}-{sl.local_hhmm(s.end, day)}" for s in slots]


@pytest.mark.parametrize(
    ("meetings", "minimum", "expected"),
    [
        (
            [((9, 30), (10, 0)), ((11, 0), (12, 0))],
            30,
            ["09:00-09:30", "10:00-11:00", "12:00-14:00", "15:00-18:00"],
        ),
        (
            [((9, 30), (10, 0)), ((11, 0), (12, 0))],
            60,
            ["10:00-11:00", "12:00-14:00", "15:00-18:00"],
        ),
        (
            [((10, 0), (11, 0)), ((10, 30), (11, 30))],
            30,
            ["09:00-10:00", "11:30-14:00", "15:00-18:00"],
        ),
        ([((8, 0), (9, 15))], 30, ["09:15-14:00", "15:00-18:00"]),
        ([((13, 30), (15, 30))], 30, ["09:00-13:30", "15:30-18:00"]),
        ([((9, 0), (10, 0)), ((10, 0), (11, 0))], 30, ["11:00-14:00", "15:00-18:00"]),
        ([((9, 0), (14, 0)), ((15, 0), (18, 0))], 30, []),
        ([], 30, ["09:00-14:00", "15:00-18:00"]),
    ],
)
def test_free_slots_table(meetings, minimum, expected):
    assert text(sl.free_slots(D, HOURS, busy(*meetings), minimum)) == expected


def test_slot_minutes_and_unsorted_busy():
    out = sl.free_slots(D, HOURS, busy(((11, 0), (12, 0)), ((9, 30), (10, 0))), 30)
    assert [s.minutes for s in out] == [30, 60, 120, 180]


def test_now_clips_and_rounds_up_to_the_next_minute():
    out = sl.free_slots(D, HOURS, [], 30, now=at(10, 7, 20))
    assert text(out) == ["10:08-14:00", "15:00-18:00"]


def test_now_exactly_on_a_minute_is_not_rounded():
    out = sl.free_slots(D, HOURS, [], 30, now=at(10, 7))
    assert text(out)[0] == "10:07-14:00"


def test_now_after_the_last_range_gives_nothing():
    assert sl.free_slots(D, HOURS, [], 30, now=at(18, 1)) == []


def test_now_clipping_drops_gaps_shorter_than_the_minimum():
    assert text(sl.free_slots(D, HOURS, [], 30, now=at(13, 45))) == ["15:00-18:00"]


def test_dst_spring_forward_is_a_23_hour_slot():
    day = dt.date(2026, 3, 29)
    out = sl.free_slots(day, ((0, 1440),), [], 30)
    assert len(out) == 1
    assert out[0].minutes == 23 * 60
    assert text(out, day) == ["00:00-24:00"]


def test_dst_fall_back_is_a_25_hour_slot():
    day = dt.date(2026, 10, 25)
    out = sl.free_slots(day, ((0, 1440),), [], 30)
    assert [s.minutes for s in out] == [25 * 60]
    assert text(out, day) == ["00:00-24:00"]


def test_working_intervals_across_the_spring_jump_is_an_hour_shorter():
    day = dt.date(2026, 3, 29)
    ((start, end),) = sl.working_intervals(day, ((60, 240),))
    assert (end - start) == dt.timedelta(hours=2)


def test_working_intervals_are_utc():
    (start, end), *_ = sl.working_intervals(D, HOURS)
    assert start == dt.datetime(2026, 12, 14, 8, 0, tzinfo=dt.UTC)
    assert start.utcoffset() == dt.timedelta(0)


def test_local_hhmm():
    assert sl.local_hhmm(at(9, 5), D) == "09:05"
    assert sl.local_hhmm(at(0), D) == "00:00"
    assert sl.local_hhmm(at(0, day=D + dt.timedelta(days=1)), D) == "24:00"


def item(start, end, *, all_day=False, transparent=False):
    return DayItem(
        google_id="g",
        calendar_id="primary",
        title="t",
        location="",
        start=start,
        end=end,
        all_day=all_day,
        start_date=D if all_day else None,
        end_date=D + dt.timedelta(days=1) if all_day else None,
        transparent=transparent,
        attendees=(),
        organizer="",
        html_link=None,
    )


def config():
    wh = {k: () for k in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
    wh["mon"] = HOURS
    return CalendarConfig("a", "b", "c", working_hours=wh)


def test_day_slots_ignores_transparent_and_all_day():
    view = DayView(
        timed=(item(at(10), at(11), transparent=True),),
        all_day=(item(at(0), at(0, day=D + dt.timedelta(days=1)), all_day=True),),
    )
    assert text(sl.day_slots(view, config(), D, None)) == ["09:00-14:00", "15:00-18:00"]


def test_day_slots_blocks_with_timed_events_and_uses_config_minimum():
    view = DayView(timed=(item(at(9, 30), at(10)), item(at(11), at(12))), all_day=())
    assert text(sl.day_slots(view, config(), D, None)) == [
        "09:00-09:30",
        "10:00-11:00",
        "12:00-14:00",
        "15:00-18:00",
    ]
    assert text(sl.day_slots(view, config(), D, None, min_minutes=60)) == [
        "10:00-11:00",
        "12:00-14:00",
        "15:00-18:00",
    ]


def test_day_slots_non_working_day_is_none_and_booked_day_is_empty():
    view = DayView(timed=(), all_day=())
    assert sl.day_slots(view, config(), D + dt.timedelta(days=1), None) is None
    full = DayView(timed=(item(at(8), at(19)),), all_day=())
    assert sl.day_slots(full, config(), D, None) == []


def test_day_slots_ranges_override_replaces_working_hours():
    sat = D + dt.timedelta(days=5)
    view = DayView(timed=(item(at(15, day=sat), at(16, day=sat)),), all_day=())
    assert sl.day_slots(view, config(), sat, None) is None
    got = sl.day_slots(view, config(), sat, None, ranges=((14 * 60, 20 * 60),))
    assert text(got, sat) == ["14:00-15:00", "16:00-20:00"]
    # default unchanged on a working day; empty override means non-working
    assert text(sl.day_slots(DayView((), ()), config(), D, None)) == ["09:00-14:00", "15:00-18:00"]
    assert sl.day_slots(DayView((), ()), config(), D, None, ranges=()) is None
