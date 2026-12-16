"""Sender lookup answer for ``email.from`` (specs/phone-signals/prd4.md section 4). Pure."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.timeutil import MADRID, parse_iso
from app.voice.normalize import fold

BODY_MAX_BYTES = 3500  # ntfy's default message limit is 4096 bytes (same budget as mail/digest.py)
LOOKUP_DAYS = 14
SHOWN_MAX = 5
LINE_MAX_CHARS = 100
_WEEKDAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


def match_sender(rows: Sequence[Mapping[str, Any]], needle: str) -> list[Mapping[str, Any]]:
    """Rows whose folded name or address contains the folded ``needle``; order kept."""
    return [r for r in rows if needle in fold(r["from_name"] or "") or needle in fold(r["from_addr"] or "")]


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= LINE_MAX_CHARS else text[: LINE_MAX_CHARS - 1] + "…"


def _line(row: Mapping[str, Any]) -> str:
    local = parse_iso(row["received_at"]).astimezone(MADRID)
    stamp = f"{_WEEKDAYS[local.weekday()]} {local.day} {local:%H:%M}"
    who = _clip(row["from_name"] or row["from_addr"] or "")
    subject = _clip(row["subject"] or "") or "(sin asunto)"
    return f"{'★ ' if row['level'] == 'vip' else ''}{stamp} · {who} — {subject}"


def format_from(quien: str, matches: Sequence[Mapping[str, Any]]) -> tuple[str, str]:
    """(title, body) for the newest ``SHOWN_MAX`` matches (rows come newest first)."""
    quien = _clip(quien)  # the spoken name has no length cap
    if not matches:
        return "Correo", f"No hay correos de «{quien}» en los últimos {LOOKUP_DAYS} días."
    lines = [_line(r) for r in matches[:SHOWN_MAX]]
    if len(matches) > SHOWN_MAX:
        lines.append(f"+{len(matches) - SHOWN_MAX} más")
    body = "\n".join(lines)
    if len(body.encode()) > BODY_MAX_BYTES:  # safety net: SHOWN_MAX clipped lines stay far below the budget
        body = body.encode()[:BODY_MAX_BYTES].decode(errors="ignore")
    return f"Correos de «{quien}» ({len(matches)})", body
