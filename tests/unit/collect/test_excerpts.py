"""Word trimming for report pages (trim_words)."""

from __future__ import annotations

import pytest

from tracehound.collect.excerpts import ELLIPSIS, trim_words


@pytest.mark.parametrize("text, n, expected", [
    ("one two three", 3, "one two three"),
    ("  one   two  ", 5, "one   two"),
    ("one two three four", 2, "one two\u2026"),
    ("one two, three", 2, "one two\u2026"),
    ("one two\u2026 three", 2, "one two\u2026"),
    ("", 4, ""),
    ("one two", 0, ""),
])
def test_trim_words_cuts_at_a_word_boundary(text, n, expected):
    """trim_words keeps at most n words and appends one ellipsis only when it shortened the text."""
    assert trim_words(text, n) == expected
    assert trim_words(text, n).count(ELLIPSIS) <= 1
