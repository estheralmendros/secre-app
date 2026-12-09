import datetime as dt

import pytest

from app import timeutil


def test_iso_utc_formats_and_converts_to_utc():
    t = dt.datetime(2026, 12, 9, 8, 42, 10, 999, tzinfo=timeutil.MADRID)
    assert timeutil.iso_utc(t) == "2026-12-09T07:42:10Z"


def test_parse_iso_roundtrip_with_z():
    t = timeutil.parse_iso("2026-12-09T07:42:10Z")
    assert t == dt.datetime(2026, 12, 9, 7, 42, 10, tzinfo=dt.UTC)
    assert timeutil.iso_utc(t) == "2026-12-09T07:42:10Z"


def test_parse_iso_accepts_offsets_and_normalises_to_utc():
    t = timeutil.parse_iso("2026-12-09T08:42:10+01:00")
    assert t == dt.datetime(2026, 12, 9, 7, 42, 10, tzinfo=dt.UTC)
    assert t.utcoffset() == dt.timedelta(0)


@pytest.mark.parametrize("bad", ["2026-12-09T08:42:10", "2026-12-09", "nope", ""])
def test_parse_iso_rejects_naive_and_garbage(bad):
    with pytest.raises(ValueError):
        timeutil.parse_iso(bad)


def test_madrid_handles_dst():
    assert timeutil.MADRID.key == "Europe/Madrid"
    winter = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC).astimezone(timeutil.MADRID)
    summer = dt.datetime(2026, 7, 9, 7, 0, tzinfo=dt.UTC).astimezone(timeutil.MADRID)
    assert (winter.hour, summer.hour) == (8, 9)


def test_utcnow_is_aware_utc():
    n = timeutil.utcnow()
    assert n.tzinfo is not None and n.utcoffset() == dt.timedelta(0)
