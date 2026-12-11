"""IMAP modified UTF-7 encoder (RFC 3501 5.1.3)."""

import pytest

from app.mail.imap_utf7 import encode


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Facturación", "Facturaci&APM-n"),
        ("A&B", "A&-B"),
        ("Recibos/2026", "Recibos/2026"),
        ("INBOX", "INBOX"),
        ("", ""),
        ("&", "&-"),
        ("日本語", "&ZeVnLIqe-"),
        ("Niño/Año", "Ni&APE-o/A&APE-o"),
        ("€", "&IKw-"),
        ("a\U0001f600b", "a&2D3eAA-b"),  # surrogate pair
        ("a/b?c", "a/b?c"),
        ("~peter/mail/&-", "~peter/mail/&--"),
    ],
)
def test_encode(name, expected):
    assert encode(name) == expected


def test_base64_slash_becomes_comma():
    assert encode("\u3fff") == "&P,8-"
