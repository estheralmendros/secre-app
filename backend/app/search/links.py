"""Short-lived signed document links (specs/local-search/prd4.md section 1.1). Pure."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac

FILE_LINK_TTL_S = 900


def _sig(key: bytes, doc_id: int, device_id: int, exp: int) -> str:
    digest = hmac.new(key, f"{doc_id}.{device_id}.{exp}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def sign_file_link(key: bytes, doc_id: int, device_id: int, now: dt.datetime) -> str:
    """'/api/v1/search/files/<doc_id>?d=<device_id>&exp=<unix seconds>&sig=<sig>'."""
    exp = int(now.timestamp()) + FILE_LINK_TTL_S
    return f"/api/v1/search/files/{doc_id}?d={device_id}&exp={exp}&sig={_sig(key, doc_id, device_id, exp)}"


def verify_file_link(key: bytes, doc_id: int, device_id: int, exp: int, sig: str, now: dt.datetime) -> bool:
    """Constant-time signature check, and ``now < exp <= now + FILE_LINK_TTL_S``."""
    ts = int(now.timestamp())
    if not ts < exp <= ts + FILE_LINK_TTL_S:
        return False
    expected = _sig(key, doc_id, device_id, exp).encode("ascii")
    return hmac.compare_digest(expected, sig.encode("utf-8", "replace"))
