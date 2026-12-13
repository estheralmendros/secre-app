"""User query text -> safe FTS5 MATCH expression (specs/local-search/prd2.md section 2). Pure."""

from __future__ import annotations

from dataclasses import dataclass

MAX_QUERY_CHARS = 200
MAX_TERMS = 12
MIN_PREFIX_CHARS = 3

_QUOTES = frozenset('"“”')


class QueryError(ValueError):
    """Message is Spanish: shown to the user as a 422."""


@dataclass(frozen=True)
class ParsedQuery:
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    match: str


def _split(q: str) -> list[tuple[str, bool, bool]]:
    """Raw terms as (text, is_phrase, is_exclusion), in order."""
    out: list[tuple[str, bool, bool]] = []
    word: list[str] = []
    phrase: list[str] | None = None
    phrase_excluded = False

    def flush_word() -> None:
        if word:
            out.append(("".join(word), False, False))
            word.clear()

    for ch in q:
        if phrase is not None:
            if ch in _QUOTES:
                out.append(("".join(phrase), True, phrase_excluded))
                phrase = None
            else:
                phrase.append(ch)
        elif ch in _QUOTES:
            phrase_excluded = word == ["-"]
            if word in (["-"], ["+"]):
                word.clear()
            flush_word()
            phrase = []
        elif ch.isspace():
            flush_word()
        else:
            word.append(ch)
    if phrase is not None:
        out.append(("".join(phrase), True, phrase_excluded))
    flush_word()
    return out


def _last_run_len(word: str) -> int:
    n = 0
    for ch in reversed(word):
        if ch.isalnum():
            n += 1
        elif n:
            break
    return n


def _fts(text: str, phrase: bool) -> str:
    quoted = '"' + text.replace('"', '""') + '"'
    if not phrase and _last_run_len(text) >= MIN_PREFIX_CHARS:
        quoted += "*"
    return quoted


def parse_query(q: str) -> ParsedQuery:
    if len(q) > MAX_QUERY_CHARS:
        raise QueryError("La búsqueda es demasiado larga (máximo 200 caracteres).")
    include: list[tuple[str, bool]] = []
    exclude: list[tuple[str, bool]] = []
    for text, is_phrase, excluded in _split(q):
        if not is_phrase:
            if len(text) > 1 and text[0] == "-":
                excluded, text = True, text[1:]
            elif text[0] == "+":
                text = text[1:]
        if not any(ch.isalnum() for ch in text):
            continue
        (exclude if excluded else include).append((text, is_phrase))
    if len(include) + len(exclude) > MAX_TERMS:
        raise QueryError("Demasiadas palabras en la búsqueda (máximo 12).")
    if not include:
        if exclude:
            raise QueryError("La búsqueda necesita al menos una palabra que no esté excluida.")
        raise QueryError("Escribe al menos una palabra para buscar.")
    match = "(" + " AND ".join(_fts(t, p) for t, p in include) + ")"
    if exclude:
        match += " NOT (" + " OR ".join(_fts(t, p) for t, p in exclude) + ")"
    return ParsedQuery(
        include=tuple(t for t, _ in include),
        exclude=tuple(t for t, _ in exclude),
        match=match,
    )
