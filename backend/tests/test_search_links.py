"""links.py: signed document links (specs/local-search/prd4.md section 1.1). Pure."""

from __future__ import annotations

import datetime as dt
from urllib.parse import parse_qs, urlsplit

import pytest

from app.search.links import FILE_LINK_TTL_S, sign_file_link, verify_file_link

KEY = b"k" * 32
NOW = dt.datetime(2026, 12, 13, 10, 0, tzinfo=dt.UTC)


def parts(url: str) -> tuple[int, int, int, str]:
    u = urlsplit(url)
    q = parse_qs(u.query)
    return int(u.path.rsplit("/", 1)[1]), int(q["d"][0]), int(q["exp"][0]), q["sig"][0]


def test_url_shape_and_expiry():
    url = sign_file_link(KEY, 412, 3, NOW)
    assert url.startswith("/api/v1/search/files/412?d=3&exp=")
    doc, dev, exp, sig = parts(url)
    assert (doc, dev) == (412, 3)
    assert exp == int(NOW.timestamp()) + FILE_LINK_TTL_S == int(NOW.timestamp()) + 900
    assert sig and "=" not in sig and "+" not in sig and "/" not in sig


def test_fresh_link_verifies():
    doc, dev, exp, sig = parts(sign_file_link(KEY, 412, 3, NOW))
    assert verify_file_link(KEY, doc, dev, exp, sig, NOW)
    assert verify_file_link(KEY, doc, dev, exp, sig, NOW + dt.timedelta(seconds=FILE_LINK_TTL_S - 1))


@pytest.mark.parametrize("field", ["doc", "dev", "exp", "sig", "key"])
def test_tampering_fails(field):
    doc, dev, exp, sig = parts(sign_file_link(KEY, 412, 3, NOW))
    key = KEY
    if field == "doc":
        doc += 1
    elif field == "dev":
        dev += 1
    elif field == "exp":
        exp += 1
    elif field == "sig":
        sig = sig[:-1] + ("A" if sig[-1] != "A" else "B")
    else:
        key = b"x" * 32
    assert not verify_file_link(key, doc, dev, exp, sig, NOW)


def test_expired_fails():
    doc, dev, exp, sig = parts(sign_file_link(KEY, 412, 3, NOW))
    assert not verify_file_link(KEY, doc, dev, exp, sig, NOW + dt.timedelta(seconds=FILE_LINK_TTL_S))
    assert not verify_file_link(KEY, doc, dev, exp, sig, NOW + dt.timedelta(hours=1))


def test_exp_too_far_ahead_fails():
    far = int(NOW.timestamp()) + FILE_LINK_TTL_S + 1
    later = sign_file_link(KEY, 1, 1, NOW + dt.timedelta(seconds=1))
    doc, dev, exp, sig = parts(later)
    assert exp == far
    assert not verify_file_link(KEY, doc, dev, exp, sig, NOW)


def test_non_ascii_sig_does_not_raise():
    assert not verify_file_link(KEY, 1, 1, int(NOW.timestamp()) + 10, "ñ" * 43, NOW)
