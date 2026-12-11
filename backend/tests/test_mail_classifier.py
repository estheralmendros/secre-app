"""classifier.compile_pattern (the rest of the classifier arrives with specs/email-triage/prd2.md)."""

import pytest
import regex

from app.mail.classifier import compile_pattern


def test_compiles_case_insensitive_version0():
    p = compile_pattern("hola")
    assert p.search("HOLA mundo")
    assert p.flags & regex.IGNORECASE
    assert p.flags & regex.VERSION0


def test_invalid_pattern_raises_regex_error():
    with pytest.raises(regex.error):
        compile_pattern("(unclosed")
