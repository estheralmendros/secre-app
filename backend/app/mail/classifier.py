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
    muted_addresses: frozenset[str]  # casefolded exact addresses (value has '@' after position 0)
    muted_domains: tuple[str, ...]  # casefolded domains, leading '@'/'.' stripped, empties dropped
    patterns: tuple[str, ...]  # raw regex strings (never casefolded)

    @classmethod
    def from_values(cls, vip: Iterable[str], muted: Iterable[str], patterns: Iterable[str]) -> TriageLists:
        parsed = [_parse_muted(v) for v in muted]
        return cls(
            vip=frozenset(v.strip().casefold() for v in vip if v.strip()),
            muted_addresses=frozenset(value for kind, value in parsed if kind == "address"),
            muted_domains=tuple(dict.fromkeys(value for kind, value in parsed if kind == "domain")),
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


def _parse_muted(raw: str) -> tuple[str, str]:
    """``(kind, value)`` of a ``muted`` entry: kind is ``address``, ``domain`` or ``ignored``.

    A value with ``@`` after position 0 is an exact address (malformed ones such as ``ana@`` are ignored);
    anything else is a domain with leading ``@``/``.`` stripped.
    """
    value = raw.strip().casefold()
    local, at, domain = value.rpartition("@")
    if at and local:
        return ("address", value) if domain and "@" not in local else ("ignored", "")
    value = value.lstrip("@.")
    return ("domain", value) if value else ("ignored", "")


def _domain_matches(domain: str, d: str) -> bool:
    return domain == d or domain.endswith("." + d)


def _is_muted(addr: str, lists: TriageLists) -> bool:
    addr = addr.casefold()
    domain = addr.rpartition("@")[2] if "@" in addr else ""
    return addr in lists.muted_addresses or any(_domain_matches(domain, d) for d in lists.muted_domains)


def matching_list_values(
    from_addr: str, vip_values: Iterable[str], muted_values: Iterable[str]
) -> tuple[list[str], list[str]]:
    """Raw stored ``vip`` and ``muted`` values that match the sender now (same parsing as ``classify``)."""
    addr = from_addr.strip().casefold()
    domain = addr.rpartition("@")[2] if "@" in addr else ""
    vip = [v for v in vip_values if v.strip() and v.strip().casefold() == addr]
    muted = []
    for raw in muted_values:
        kind, value = _parse_muted(raw)
        if (kind == "address" and value == addr) or (
            kind == "domain" and domain and _domain_matches(domain, value)
        ):
            muted.append(raw)
    return vip, muted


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
    """First match wins: vip, muted (address or domain), pattern, newsletter headers, default."""
    if msg.from_addr.casefold() in lists.vip:
        return Classification("vip", "vip")
    if _is_muted(msg.from_addr, lists):
        return Classification("noise", "muted")
    if _pattern_matches(msg, lists.patterns, on_pattern_problem):
        return Classification("noise", "pattern")
    if _is_newsletter(msg):
        return Classification("noise", "newsletter")
    return Classification("normal", "default")
