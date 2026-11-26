"""The news adapter's citation rules: body links and attribution phrases (Requirements 17.1-17.10)."""

from __future__ import annotations

import pytest

from tracehound.adapters.base import CitationContext
from tracehound.adapters.news import NewsAdapter
from tracehound.analyse.citations import SourceNameMatcher, find_all_citations
from tracehound.collect.records import ExtractedDocument, Link
from tracehound.config import CitedSourceName, PrimarySettings
from tracehound.profiles import AccessNotes, SourceProfile

NEWS = NewsAdapter()


def profile(key: str, name: str) -> SourceProfile:
    return SourceProfile(key=key, name=name, adapter="news", kind="newspaper", region=None,
                         domains=(f"{key}.test",), aliases=(), access=AccessNotes("open"))


PROFILES = {"dailytest": profile("dailytest", "Daily Test"), "examplewire": profile("examplewire", "Example Wire")}
CITED = (CitedSourceName("example", "Example", (), ("example.test",), "agency"),)


def ctx() -> CitationContext:
    return CitationContext(corpus_by_url={}, corpus_by_external_id={}, profiles=PROFILES, cited_sources=CITED,
                           primary=PrimarySettings(),
                           matcher=SourceNameMatcher(PROFILES, CITED, NEWS.shipped_sources()))


def story(*sentences: str, links=()) -> ExtractedDocument:
    return ExtractedDocument(
        id="d-1", source="dailytest", profile="dailytest", url="https://dailytest.test/1",
        canonical_url="https://dailytest.test/1", external_ids=(), headline=sentences[0], headline_rebuilt=False,
        summary="", authors=(), venue=None, published_at=None, date="2025-03-02", date_estimated=False,
        type="story", found_by="listing", access="direct", text=" ".join(sentences[1:]), sentences=sentences,
        links=tuple(links), references=(), text_status="full")


@pytest.mark.parametrize("sentence, expected", [
    ("The vote passed, according to Example Wire.", ("examplewire", "credit", "according to Example Wire")),
    ("Example Wire reported the vote.", ("examplewire", "credit", "Example Wire reported")),
    ("Example Wire reports that the vote passed.", ("examplewire", "credit", "Example Wire reports")),
    ("The vote was reported by Example Wire.", ("examplewire", "credit", "reported by Example Wire")),
    ("Example Wire said the vote passed.", ("examplewire", "credit", "Example Wire said")),
    ("Officials told Reuters on Monday.", ("reuters", "credit", "told Reuters")),
    ("She spoke in an interview with AFP.", ("afp", "credit", "in an interview with AFP")),
    ("Example Wire, citing officials, wrote it.", ("examplewire", "credit", "Example Wire, citing")),
    ("It follows a report by Example.", ("example", "credit", "a report by Example")),
    ("Example Wire revealed the plan.", ("examplewire", "credit", "Example Wire revealed")),
    ("The plan was first reported by Example Wire.", ("examplewire", "first_credit",
                                                      "first reported by Example Wire")),
    ("As first reported by example wire, the board met.", ("examplewire", "first_credit",
                                                           "as first reported by example wire")),
    ("Example Wire first reported the plan.", ("examplewire", "first_credit", "Example Wire first reported")),
    ("The Associated Press was first to report it.", ("ap", "first_credit",
                                                      "The Associated Press was first to report")),
    ("Example Wire covered the vote.", None),
    ("Daily Test reported the vote.", None),   # the story's own source
])
def test_credit_patterns(sentence, expected):
    """Each attribution phrase gives a credit or first_credit to the longest name, with the phrase as evidence;
    first_credit wins; a credit of the story's own source is dropped (Requirements 17.1-17.10, 9.11)."""
    batch = find_all_citations([story("Headline", sentence)], NEWS, ctx())
    got = [(c.to_source, c.kind, c.evidence) for c in batch.citations]
    assert got == ([] if expected is None else [expected])
    if expected is not None:
        assert batch.citations[0].sentence_indexes == (1,) and batch.citations[0].resolution == "name"


def test_links_are_raw_link_citations_with_url_evidence():
    """Every body link is a link citation whose evidence is the target URL, never anchor text (Requirement 17.1)."""
    links = (Link("https://examplewire.test/story", "a great scoop", 2), Link("https://reuters.com/x", "here", None))
    raws = NEWS.find_citations(story("Headline", "One.", "Two.", links=links), ctx())
    assert [(c.kind, c.href, c.evidence, c.sentence_indexes) for c in raws] == [
        ("link", "https://examplewire.test/story", "https://examplewire.test/story", (2,)),
        ("link", "https://reuters.com/x", "https://reuters.com/x", ())]
    batch = find_all_citations([story("Headline", "One.", "Two.", links=links)], NEWS, ctx())
    assert [(c.to_source, c.resolution) for c in batch.citations] == [("examplewire", "domain"), ("reuters", "domain")]
    assert NEWS.cited_documents(batch.citations, None) == []
