"""Turn the raw header and text bytes of a message into a ``ParsedEmail``. Pure: no I/O, never raises."""

from __future__ import annotations

import datetime as dt
import email.parser
import email.policy
import re
from collections.abc import Mapping
from dataclasses import dataclass
from email.header import decode_header
from email.message import Message
from email.utils import getaddresses
from html.parser import HTMLParser

EXCERPT_MAX_CHARS = 300
MAX_FROM_NAME = 200
MAX_SUBJECT = 500
MAX_MESSAGE_ID = 500
MAX_HEADER_VALUE = 256
HEADER_KEYS = ("to", "list_id", "list_unsubscribe", "precedence")

_WS = re.compile(r"\s+")


@dataclass(frozen=True)
class ParsedEmail:
    message_id: str | None
    from_addr: str  # lowercased address, '' when absent/unparseable
    from_name: str
    subject: str
    received_at: dt.datetime  # = RawMessage.internaldate (UTC)
    headers: Mapping[str, str | None]  # keys: to, list_id, list_unsubscribe, precedence
    excerpt: str

    @property
    def from_domain(self) -> str:
        """Part after the last '@', lowercased; '' if none."""
        _, at, domain = self.from_addr.rpartition("@")
        return domain.lower() if at else ""


def _collapse(s: str) -> str:
    return _WS.sub(" ", s).strip()


def _decode_words(raw: str) -> str:
    """RFC 2047 decode; any error falls back to the raw value."""
    try:
        parts: list[str] = []
        for chunk, charset in decode_header(raw):
            if isinstance(chunk, bytes):
                try:
                    parts.append(chunk.decode(charset or "ascii", "replace"))
                except LookupError:
                    parts.append(chunk.decode("utf-8", "replace"))
            else:
                parts.append(chunk)
        return "".join(parts)
    except Exception:
        return raw.encode("utf-8", "replace").decode("utf-8", "replace")


def _raw_header(msg: Message, name: str) -> str | None:
    for key, value in msg.raw_items():
        if key.lower() == name:
            # Unencoded 8-bit header bytes (SMTPUTF8 mail) arrive as surrogate escapes, which SQLite and
            # JSON cannot store: read them as UTF-8, anything invalid becomes U+FFFD.
            return str(value).encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return None


def _text_header(msg: Message, name: str, limit: int) -> str | None:
    raw = _raw_header(msg, name)
    if raw is None:
        return None
    return _collapse(_decode_words(raw))[:limit]


def _from(msg: Message) -> tuple[str, str]:
    raw = _raw_header(msg, "from")
    if not raw:
        return "", ""
    try:
        entries = getaddresses([raw])
    except Exception:
        return "", ""
    if not entries:
        return "", ""
    name, addr = entries[0]
    addr = addr.strip().lower()
    if "@" not in addr:
        addr = ""
    return _collapse(_decode_words(name))[:MAX_FROM_NAME], addr


class _TextOnly(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("br", "p", "div", "tr", "li"):
            self.chunks.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("p", "div", "tr", "li"):
            self.chunks.append(" ")

    def handle_data(self, data):
        if not self._skip:
            self.chunks.append(data)


def _html_to_text(html: str) -> str:
    parser = _TextOnly()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass
    return "".join(parser.chunks)  # convert_charrefs=True already decoded the entities (once)


def _part_text(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, "replace")
    except LookupError:
        return payload.decode("utf-8", "replace")


def _excerpt(msg: Message) -> str:
    plain: str | None = None
    html: str | None = None
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype == "text/plain" and plain is None:
            plain = _collapse(_part_text(part))
        elif ctype == "text/html" and html is None:
            html = _collapse(_html_to_text(_part_text(part)))
    text = plain or html or ""
    if len(text) > EXCERPT_MAX_CHARS:
        text = text[: EXCERPT_MAX_CHARS - 1] + "…"
    return text


def _empty(received_at: dt.datetime) -> ParsedEmail:
    return ParsedEmail(None, "", "", "", received_at, dict.fromkeys(HEADER_KEYS), "")


def parse_message(header: bytes, text: bytes, internaldate: dt.datetime) -> ParsedEmail:
    """Never raises: whatever cannot be read becomes ``''``/``None``."""
    try:
        msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(header + b"\r\n" + text)
        if not msg.keys():  # no recognisable header at all: unreadable
            return _empty(internaldate)
        name, addr = _from(msg)
        message_id = _text_header(msg, "message-id", MAX_MESSAGE_ID)
        return ParsedEmail(
            message_id=message_id or None,
            from_addr=addr,
            from_name=name,
            subject=_text_header(msg, "subject", MAX_SUBJECT) or "",
            received_at=internaldate,
            headers={k: _text_header(msg, k.replace("_", "-"), MAX_HEADER_VALUE) for k in HEADER_KEYS},
            excerpt=_excerpt(msg),
        )
    except Exception:
        return _empty(internaldate)
