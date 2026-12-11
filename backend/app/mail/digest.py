"""Digest and weekly-summary texts (specs/email-triage/prd3.md section 3). Pure: no I/O."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

LINE_MAX_CHARS = 100
BODY_MAX_BYTES = 3500  # ntfy's default message limit is 4096 bytes
MAX_LINES = 40


@dataclass(frozen=True)
class DigestItem:
    from_name: str
    from_addr: str
    subject: str


def _line(item: DigestItem) -> str:
    sender = item.from_name or item.from_addr or "(desconocido)"
    line = f"{sender} — {item.subject or '(sin asunto)'}"
    return line if len(line) <= LINE_MAX_CHARS else line[: LINE_MAX_CHARS - 1] + "…"


def _body(items: Sequence[DigestItem]) -> str:
    lines = [_line(i) for i in items]
    total = len(lines)
    shown = min(total, MAX_LINES)
    while shown > 0:
        candidate = lines[:shown] + ([f"+{total - shown} más"] if shown < total else [])
        text = "\n".join(candidate)
        if len(text.encode()) <= BODY_MAX_BYTES:
            return text
        shown -= 1
    return f"+{total} más"


def format_digest(items: Sequence[DigestItem]) -> tuple[str, str]:
    n = len(items)
    return f"Correo del día: {n} {'mensaje' if n == 1 else 'mensajes'}", _body(items)


def format_archived_summary(items: Sequence[DigestItem]) -> tuple[str, str]:
    n = len(items)
    return f"Archivado esta semana: {n} {'correo' if n == 1 else 'correos'}", _body(items)
