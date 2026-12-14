"""Pure text normalization for voice commands (specs/phone-signals/prd3.md section 1).

``origin`` keeps an exact map from every normalized character back to the source text, so regex groups
matched on the normalized text can be returned as what the user really said."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

_KEEP = frozenset("ñÑ")


@dataclass(frozen=True)
class Normalized:
    source: str  # the original text
    text: str  # normalized
    origin: tuple[int, ...]  # origin[i] = index in `source` of normalized char i


def _is_mark(ch: str) -> bool:
    return unicodedata.category(ch) == "Mn"


def _is_punct(ch: str) -> bool:
    return unicodedata.category(ch).startswith("P")


def _strip_marks(ch: str) -> str:
    """One NFC character -> NFD without combining marks, except the tilde of n-tilde."""
    if ch in _KEEP:
        return ch
    return "".join(c for c in unicodedata.normalize("NFD", ch) if not _is_mark(c))


def _clusters(text: str) -> list[tuple[str, int]]:
    """(NFC cluster, index of its base character in ``text``): a base plus its combining marks."""
    out: list[tuple[str, int]] = []
    i, size = 0, len(text)
    while i < size:
        j = i + 1
        while j < size and _is_mark(text[j]):
            j += 1
        out.extend((c, i) for c in unicodedata.normalize("NFC", text[i:j]))
        i = j
    return out


def normalize(text: str) -> Normalized:
    chars: list[tuple[str, int]] = []  # (normalized char, origin); " " marks a whitespace run
    for ch, idx in _clusters(text):
        if ch.isspace():
            chars.append((" ", idx))
            continue
        for out in _strip_marks(ch).casefold():
            if not _is_mark(out):
                chars.append((out, idx))

    tokens: list[list[tuple[str, int]]] = []
    current: list[tuple[str, int]] = []
    space_origin: list[int] = []
    for ch, idx in chars + [(" ", -1)]:
        if ch != " ":
            current.append((ch, idx))
            continue
        start, end = 0, len(current)
        while start < end and _is_punct(current[start][0]):
            start += 1
        while end > start and _is_punct(current[end - 1][0]):
            end -= 1
        if end > start:
            tokens.append(current[start:end])
            space_origin.append(idx)
        current = []

    out_chars: list[str] = []
    origin: list[int] = []
    for k, token in enumerate(tokens):
        if k:
            out_chars.append(" ")
            origin.append(space_origin[k - 1] if space_origin[k - 1] >= 0 else token[0][1])
        for ch, idx in token:
            out_chars.append(ch)
            origin.append(idx)
    return Normalized(text, "".join(out_chars), tuple(origin))


def fold(text: str) -> str:
    return normalize(text).text


def fold_pattern(pattern: str) -> str:
    """Accent stripping only (never casefold a regex source: ``\\S`` would become ``\\s``)."""
    return "".join(_strip_marks(ch) for ch, _ in _clusters(pattern))


def original_span(n: Normalized, start: int, end: int) -> str:
    """Source slice for the normalized span ``[start, end)``, trimmed of spaces and edge punctuation."""
    if start >= end:
        return ""
    src = n.source
    lo, hi = n.origin[start], n.origin[end - 1] + 1
    while hi < len(src) and _is_mark(src[hi]):
        hi += 1
    span = src[lo:hi]
    while span and (span[0].isspace() or _is_punct(span[0])):
        span = span[1:]
    while span and (span[-1].isspace() or _is_punct(span[-1])):
        span = span[:-1]
    return span
