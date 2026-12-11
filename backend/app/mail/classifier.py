"""Email classifier (specs/email-triage/prd2.md section 3). Pure: no I/O; ``classify`` takes parsed mail and
the triage lists and returns a level and the reason. It runs in ``asyncio.to_thread`` (regex with
``concurrent=True`` releases the GIL).

``compile_pattern`` is shared with the lists API so both agree on what a valid pattern is.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

import regex

from app.mail.parse import ParsedEmail
from app.rules import conditions

PATTERN_FLAGS = regex.VERSION0 | regex.IGNORECASE

Level = Literal["vip", "normal", "noise"]
Reason = Literal["vip", "muted", "pattern", "newsletter", "default"]

_NOREPLY = re.compile(r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply)")
_BULK_PRECEDENCE = frozenset({"bulk", "list", "junk"})


@dataclass(frozen=True)
class TriageLists:
    vip: frozenset[str]  # casefolded addresses
    muted: tuple[str, ...]  # casefolded domains, leading '@'/'.' stripped, empties dropped
    patterns: tuple[str, ...]  # raw regex strings (never casefolded)

    @classmethod
    def from_values(cls, vip: Iterable[str], muted: Iterable[str], patterns: Iterable[str]) -> TriageLists:
        domains = (v.strip().casefold().lstrip("@.") for v in muted)
        return cls(
            vip=frozenset(v.strip().casefold() for v in vip if v.strip()),
            muted=tuple(dict.fromkeys(d for d in domains if d)),
            patterns=tuple(p for p in patterns if p),
        )


@dataclass(frozen=True)
class Classification:
    level: Level
    reason: Reason


@functools.lru_cache(maxsize=256)
def compile_pattern(p: str) -> regex.Pattern:
    """Compile a user pattern with the classifier's flags; raises ``regex.error`` when invalid."""
    return regex.compile(p, PATTERN_FLAGS)


def _is_muted(domain: str, muted: tuple[str, ...]) -> bool:
    return any(domain == d or domain.endswith("." + d) for d in muted)


def _pattern_matches(
    msg: ParsedEmail, patterns: tuple[str, ...], on_problem: Callable[[str, str], None] | None
) -> bool:
    targets = (f"{msg.from_name} <{msg.from_addr}>", msg.subject)
    for pattern in patterns:
        try:
            compiled = compile_pattern(pattern)
        except regex.error:
            if on_problem:
                on_problem(pattern, "invalid")
            continue
        try:
            for value in targets:
                found = compiled.search(
                    value[: conditions.MATCH_MAX_CHARS], timeout=conditions.MATCH_TIMEOUT_S, concurrent=True
                )
                if found:
                    return True
        except TimeoutError:
            if on_problem:
                on_problem(pattern, "timeout")
    return False


def _is_newsletter(msg: ParsedEmail) -> bool:
    h = msg.headers
    precedence = (h.get("precedence") or "").strip().casefold()
    return (
        h.get("list_unsubscribe") is not None
        or h.get("list_id") is not None
        or precedence in _BULK_PRECEDENCE
        or bool(_NOREPLY.match(msg.from_addr.partition("@")[0]))
    )


def classify(
    msg: ParsedEmail, lists: TriageLists, on_pattern_problem: Callable[[str, str], None] | None = None
) -> Classification:
    """First match wins: vip, muted domain, pattern, newsletter headers, default."""
    if msg.from_addr.casefold() in lists.vip:
        return Classification("vip", "vip")
    if _is_muted(msg.from_domain, lists.muted):
        return Classification("noise", "muted")
    if _pattern_matches(msg, lists.patterns, on_pattern_problem):
        return Classification("noise", "pattern")
    if _is_newsletter(msg):
        return Classification("noise", "newsletter")
    return Classification("normal", "default")
