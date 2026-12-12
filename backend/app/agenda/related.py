"""Related-email ranking (specs/calendar/prd3.md section 2). Pure."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import regex

WORD_MIN = 4
RELATED_DAYS = 14
RELATED_MAX = 5
CANDIDATES_MAX = 500
STOPWORDS = frozenset(
    {
        # Spanish
        "para", "como", "este", "esta", "estos", "estas", "sobre", "entre", "desde", "hasta", "pero",
        "porque", "cuando", "donde", "todo", "todos", "nuestra", "nuestro", "reunión", "reunion",
        "llamada", "cita", "semanal", "diaria",
        # English
        "with", "from", "that", "this", "about", "your", "have", "will", "meeting", "call", "sync",
        "weekly", "daily",
    }
)  # fmt: skip


@dataclass(frozen=True)
class EmailCandidate:
    email_id: int
    from_name: str
    from_addr: str
    subject: str
    received_at: str  # iso_utc, as stored


def title_words(text: str) -> frozenset[str]:
    words = (w.casefold() for w in regex.findall(r"\w+", text))
    return frozenset(w for w in words if len(w) >= WORD_MIN and not w.isdigit() and w not in STOPWORDS)


def rank_related(
    by_address: Sequence[EmailCandidate],
    recent: Sequence[EmailCandidate],
    words: frozenset[str],
    limit: int = RELATED_MAX,
) -> list[EmailCandidate]:
    chosen = list(by_address)
    seen = {c.email_id for c in chosen}
    if words:
        for c in recent:
            if c.email_id not in seen and title_words(c.subject) & words:
                chosen.append(c)
                seen.add(c.email_id)
    return chosen[:limit]
