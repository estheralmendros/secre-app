"""Email classifier: compile_pattern and classify."""

import datetime as dt

import pytest
import regex

from app.mail import classifier
from app.mail.classifier import Classification, TriageLists, classify, compile_pattern
from app.mail.parse import ParsedEmail
from app.rules import conditions


def test_compiles_case_insensitive_version0():
    p = compile_pattern("hola")
    assert p.search("HOLA mundo")
    assert p.flags & regex.IGNORECASE
    assert p.flags & regex.VERSION0


def test_invalid_pattern_raises_regex_error():
    with pytest.raises(regex.error):
        compile_pattern("(unclosed")


# --- classify (specs/email-triage/prd2.md section 3) ---

NOW = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)


def msg(addr="a@b.com", name="", subject="", **headers) -> ParsedEmail:
    hdr = {"to": None, "list_id": None, "list_unsubscribe": None, "precedence": None}
    hdr.update(headers)
    return ParsedEmail(None, addr, name, subject, NOW, hdr, "")


def lists(vip=(), muted=(), patterns=()) -> TriageLists:
    return TriageLists.from_values(vip, muted, patterns)


def result(m, tl=None, problems=None):
    cb = (lambda p, why: problems.append((p, why))) if problems is not None else None
    c = classify(m, tl or lists(), cb)
    return c.level, c.reason


def test_from_values_normalizes():
    tl = TriageLists.from_values(
        [" Boss@Example.com ", ""], ["@Example.com", ".News.org", "", "  "], ["Factura\\s+\\d+"]
    )
    assert tl.vip == frozenset({"boss@example.com"})
    assert tl.muted_domains == ("example.com", "news.org")
    assert tl.muted_addresses == frozenset()
    assert tl.patterns == ("Factura\\s+\\d+",)


def test_vip_wins_over_everything_and_is_case_insensitive():
    m = msg("Boss@Example.COM", subject="factura 1", list_unsubscribe="<x>")
    tl = lists(vip=["boss@example.com"], muted=["example.com"], patterns=["factura"])
    assert result(m, tl) == ("vip", "vip")


@pytest.mark.parametrize(
    ("addr", "expected"),
    [
        ("a@example.com", ("noise", "muted")),
        ("a@news.example.com", ("noise", "muted")),
        ("a@myexample.com", ("normal", "default")),
        ("a@example.com.evil.org", ("normal", "default")),
    ],
)
@pytest.mark.parametrize("entry", ["example.com", "@example.com", ".example.com"])
def test_muted_domains(addr, expected, entry):
    assert result(msg(addr), lists(muted=[entry])) == expected


def test_muted_address_mutes_only_that_sender():
    tl = lists(muted=["ana@ruiz.es"])
    assert result(msg("ana@ruiz.es"), tl) == ("noise", "muted")
    assert result(msg("ANA@Ruiz.ES"), tl) == ("noise", "muted")
    assert result(msg("luis@ruiz.es"), tl) == ("normal", "default")
    assert result(msg("ana@mail.ruiz.es"), tl) == ("normal", "default")


def test_muted_address_value_is_normalized_and_split_from_domains():
    tl = lists(muted=[" ANA@Ruiz.ES ", "@news.org", "ana@", "@"])
    assert tl.muted_addresses == frozenset({"ana@ruiz.es"})
    assert tl.muted_domains == ("news.org",)


@pytest.mark.parametrize("entry", ["ruiz.es", "@ruiz.es"])
def test_muted_domain_mutes_everyone_and_subdomains(entry):
    tl = lists(muted=[entry])
    for addr in ("ana@ruiz.es", "luis@ruiz.es", "x@mail.ruiz.es"):
        assert result(msg(addr), tl) == ("noise", "muted")


def test_vip_address_wins_over_muted_address():
    tl = lists(vip=["ana@ruiz.es"], muted=["ana@ruiz.es"])
    assert result(msg("ana@ruiz.es"), tl) == ("vip", "vip")


def test_malformed_muted_address_is_ignored():
    assert result(msg("ana@ruiz.es"), lists(muted=["ana@"])) == ("normal", "default")


def test_matching_list_values_returns_raw_stored_values():
    vip, muted = classifier.matching_list_values(
        "Ana@Ruiz.es",
        ["ANA@ruiz.es", "luis@ruiz.es"],
        ["ana@ruiz.es", "Ruiz.es", "@RUIZ.es", "other.org", "luis@ruiz.es"],
    )
    assert vip == ["ANA@ruiz.es"]
    assert muted == ["ana@ruiz.es", "Ruiz.es", "@RUIZ.es"]


def test_matching_list_values_subdomain_and_no_match():
    vip, muted = classifier.matching_list_values("x@news.example.com", [], ["Example.com", "ana@"])
    assert (vip, muted) == ([], ["Example.com"])


def test_pattern_on_subject_and_display_name():
    tl = lists(patterns=[r"factura\s+\d+"])
    assert result(msg(subject="FACTURA 123"), tl) == ("noise", "pattern")
    assert result(msg(subject="factura"), tl) == ("normal", "default")
    tl = lists(patterns=["^Promo Team <"])
    assert result(msg("p@x.com", name="Promo Team"), tl) == ("noise", "pattern")


def test_invalid_pattern_is_skipped_and_reported_once():
    problems = []
    tl = lists(patterns=["(unclosed", "hola"])
    assert result(msg(subject="hola"), tl, problems) == ("noise", "pattern")
    assert problems == [("(unclosed", "invalid")]


def test_timing_out_pattern_is_skipped_and_reported_once(monkeypatch):
    monkeypatch.setattr(conditions, "MATCH_TIMEOUT_S", 0.01)
    problems = []
    tl = lists(patterns=["^(a|aa)+$", "ok"])
    m = msg(name="a" * 40 + "!", subject="a" * 40 + "! ok")
    assert result(m, tl, problems) == ("noise", "pattern")
    assert problems == [("^(a|aa)+$", "timeout")]


def test_pattern_problems_without_callback_are_ignored():
    assert result(msg(subject="x"), lists(patterns=["(bad"])) == ("normal", "default")


def test_patterns_are_cached():
    classifier.compile_pattern.cache_clear()
    for _ in range(3):
        classify(msg(subject="x"), lists(patterns=["zzz"]))
    assert classifier.compile_pattern.cache_info().hits >= 2


@pytest.mark.parametrize(
    "m",
    [
        msg(list_unsubscribe="<mailto:x>"),
        msg(list_id="<l.example.com>"),
        msg(precedence=" Bulk "),
        msg(precedence="LIST"),
        msg(precedence="junk"),
        msg("noreply@x.com"),
        msg("no-reply@x.com"),
        msg("no_reply+x@x.com"),
        msg("donotreply@x.com"),
        msg("do-not-reply@x.com"),
        msg("noreplyx@x.com"),
    ],
)
def test_newsletter_signals(m):
    assert result(m) == ("noise", "newsletter")


@pytest.mark.parametrize("m", [msg(precedence="first-class"), msg("reply@x.com"), msg("xnoreply@x.com")])
def test_not_newsletter(m):
    assert result(m) == ("normal", "default")


def test_default_and_empty():
    assert result(msg("someone@x.com", subject="hi")) == ("normal", "default")
    assert classify(msg(""), lists()) == Classification("normal", "default")
