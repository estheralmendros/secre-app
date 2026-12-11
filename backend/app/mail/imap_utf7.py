"""IMAP modified UTF-7 (RFC 3501 5.1.3), encode only. Pure."""

from __future__ import annotations

import base64


def _printable(ch: str) -> bool:
    return " " <= ch <= "~"


def _flush(run: list[str], out: list[str]) -> None:
    if run:
        raw = "".join(run).encode("utf-16-be")
        out.append("&" + base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",") + "-")
        run.clear()


def encode(name: str) -> str:
    """``Facturación`` -> ``Facturaci&APM-n``: printable ASCII as is, ``&`` as ``&-``, other runs in
    modified base64 of UTF-16BE."""
    out: list[str] = []
    run: list[str] = []
    for ch in name:
        if _printable(ch):
            _flush(run, out)
            out.append("&-" if ch == "&" else ch)
        else:
            run.append(ch)
    _flush(run, out)
    return "".join(out)
