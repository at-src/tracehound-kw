"""Excerpt limits (Requirements 13.1-13.8)."""

from __future__ import annotations

import pytest

from tracehound.collect.excerpts import clip, clip_excerpts
from tracehound.collect.records import ExtractedDocument, doc_id
from tracehound.config import ExcerptSettings


@pytest.mark.parametrize("text, n, expected", [
    ("one two three", 3, "one two three"),
    ("  one   two  ", 5, "one   two"),
    ("one two three four", 2, "one two\u2026"),
    ("one two, three", 2, "one two\u2026"),
    ("", 4, ""),
])
def test_clip_cuts_at_a_word_boundary(text, n, expected):
    """clip keeps at most n words and appends one ellipsis only when it shortened the text (Requirement 13.2)."""
    assert clip(text, n) == expected


def _doc(summary: str) -> ExtractedDocument:
    url = "https://alpha.test/n/1"
    return ExtractedDocument(
        id=doc_id(url), source="alpha", profile="alpha", url=url, canonical_url=url, external_ids=(),
        headline=" ".join(["Long"] * 40), headline_rebuilt=False, summary=summary, authors=(), venue=None,
        published_at=None, date=None, date_estimated=False, type="note", found_by="listing", access="direct",
        text="full text " * 50, sentences=(), links=(), references=(), text_status="full")


def test_clip_excerpts_clips_the_summary_only():
    """The summary is clipped to max_words; the headline is kept as extracted; no excerpt with a limit of 0
    (Requirements 13.1, 13.3)."""
    doc = _doc(" ".join(f"w{i}" for i in range(30)))
    out = clip_excerpts(doc, ExcerptSettings(max_words=5, max_per_document=2))
    assert out.summary == "w0 w1 w2 w3 w4\u2026"
    assert out.headline == doc.headline
    assert clip_excerpts(doc, ExcerptSettings(max_words=5, max_per_document=0)).summary == ""
