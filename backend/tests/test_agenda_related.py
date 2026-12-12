"""Related-email ranking (specs/calendar/prd3.md section 2). Pure."""

from app.agenda import related as rel
from app.agenda.related import EmailCandidate


def cand(i, subject="x", addr="a@x.com"):
    return EmailCandidate(i, "N", addr, subject, f"2026-12-{i:02d}T10:00:00Z")


def test_title_words_drops_short_digits_and_stopwords():
    assert rel.title_words("Revisión trimestral 2027 con Ana") == {"revisión", "trimestral"}
    assert rel.title_words("Reunión semanal") == set()
    assert rel.title_words("Weekly SYNC with Budget") == {"budget"}


def test_title_words_casefold_and_unicode():
    assert rel.title_words("STRASSE Ñandú") == {"strasse", "ñandú"}
    assert rel.title_words("") == frozenset()


def test_constants():
    assert (rel.WORD_MIN, rel.RELATED_DAYS, rel.RELATED_MAX, rel.CANDIDATES_MAX) == (4, 14, 5, 500)


def test_address_matches_first_then_three_newest_word_matches():
    by_addr = [cand(12, "q"), cand(11, "q")]
    recent = [cand(i, "budget plan") for i in (10, 9, 8, 7)]
    out = rel.rank_related(by_addr, recent, frozenset({"budget"}))
    assert [c.email_id for c in out] == [12, 11, 10, 9, 8]


def test_email_matching_both_appears_once():
    both = cand(12, "budget")
    out = rel.rank_related([both], [both, cand(11, "budget")], frozenset({"budget"}))
    assert [c.email_id for c in out] == [12, 11]


def test_empty_words_only_address_matches():
    out = rel.rank_related([cand(5)], [cand(9, "budget")], frozenset())
    assert [c.email_id for c in out] == [5]


def test_non_matching_recent_is_skipped_and_limit_applies():
    out = rel.rank_related([], [cand(9, "other"), cand(8, "budget")], frozenset({"budget"}), limit=1)
    assert [c.email_id for c in out] == [8]
