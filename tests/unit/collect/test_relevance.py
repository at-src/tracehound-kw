"""Relevance filter (Requirements 10.1-10.3, 10.6)."""

from __future__ import annotations

import dataclasses

import pytest

from tracehound.collect.records import ExtractedDocument, doc_id
from tracehound.collect.relevance import EXEMPT_FOUND_BY, is_exempt, relevance
from tracehound.config import RelevanceSettings, Subject

SUBJECT = Subject("Jane Example", ("J. Example",))


def make_doc(headline: str, text: str, found_by: str = "listing") -> ExtractedDocument:
    return ExtractedDocument(
        id=doc_id("https://a.test/x"), source="s", profile="s", url="https://a.test/x",
        canonical_url="https://a.test/x", external_ids=(), headline=headline, headline_rebuilt=False, summary="",
        authors=(), venue=None, published_at=None, date=None, date_estimated=False, type="story",
        found_by=found_by, access="direct", text=text, sentences=(), links=(), references=(), text_status="full")


@pytest.mark.parametrize("headline, text, settings, expected", [
    ("Budget news", "Nothing here.", RelevanceSettings(), (False, 0, 0, 0)),
    ("Budget news", "jane example spoke.", RelevanceSettings(), (True, 1, 0, 1)),
    ("Budget news", "Janet Examples spoke.", RelevanceSettings(), (False, 0, 0, 0)),
    ("Jane Example speaks", "Nothing.", RelevanceSettings(min_mentions=2), (True, 2, 1, 0)),
    ("Jane Example speaks", "Nothing.", RelevanceSettings(min_mentions=2, headline_counts_double=False),
     (False, 1, 1, 0)),
    # A leading copy of the headline in the text is not counted again.
    ("Jane Example speaks", "Jane Example speaks\nJ. Example said.", RelevanceSettings(), (True, 3, 1, 1)),
    ("Budget", "Jane Example spoke.", RelevanceSettings(keywords_any=("tax",)), (False, 1, 0, 1)),
    ("Tax budget", "Jane Example spoke.", RelevanceSettings(keywords_any=("tax",)), (True, 1, 0, 1)),
    ("Budget", "Jane Example on taxes.", RelevanceSettings(keywords_any=("tax",)), (False, 1, 0, 1)),
])
def test_relevance(headline, text, settings, expected):
    """Requirements 10.1-10.3: word-bounded mentions, headline weight, minimum mentions and keywords."""
    r = relevance(make_doc(headline, text), SUBJECT, settings)
    assert (r.relevant, r.mentions, r.headline_mentions, r.text_mentions) == expected


@pytest.mark.parametrize("found_by", sorted(EXEMPT_FOUND_BY))
def test_exempt_documents_are_relevant(found_by):
    """Requirement 10.6: seeds, citations, link lists and upstream documents are always kept."""
    doc = make_doc("Budget", "Nothing here.", found_by)
    assert is_exempt(doc)
    assert relevance(doc, SUBJECT, RelevanceSettings(min_mentions=5)).relevant
    assert not is_exempt(dataclasses.replace(doc, found_by="search"))
