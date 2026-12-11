"""Email classifier. Pure: no I/O.

This module currently holds only ``compile_pattern``, shared by the lists API and the classifier so both
agree on what a valid pattern is. specs/email-triage/prd2.md adds ``TriageLists``, ``Classification`` and
``classify`` here.
"""

from __future__ import annotations

import regex

PATTERN_FLAGS = regex.VERSION0 | regex.IGNORECASE


def compile_pattern(p: str) -> regex.Pattern:
    """Compile a user pattern with the classifier's flags; raises ``regex.error`` when invalid."""
    return regex.compile(p, PATTERN_FLAGS)
