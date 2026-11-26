"""Tests for rule-based sentence splitting (Requirements 16.5, 16.6)."""

from __future__ import annotations

import pytest

from tracehound.analyse.sentences import split_sentences


@pytest.mark.parametrize("text, expected", [
    ("", ()),
    ("One. Two! Three?", ("One.", "Two!", "Three?")),
    ("Mr. Smith met Dr. Lee. They spoke.", ("Mr. Smith met Dr. Lee.", "They spoke.")),
    ("The U.S. Senate voted. It passed.", ("The U.S. Senate voted.", "It passed.")),
    ("It cost 3.5 million. Then 4.2 more.", ("It cost 3.5 million.", "Then 4.2 more.")),
    ('"It is ready," she said. "We start Monday." He nodded.',
     ('"It is ready," she said.', '"We start Monday."', "He nodded.")),
    ("J. R. Example wrote it. Done.", ("J. R. Example wrote it.", "Done.")),
    ("First line\nSecond   line. Third.", ("First line", "Second line.", "Third.")),
    ("lower case after. stop stays", ("lower case after. stop stays",)),
])
def test_split_sentences(text, expected):
    """Requirements 16.5, 16.6: abbreviations, decimals, quotes and line breaks."""
    assert split_sentences(text) == expected
