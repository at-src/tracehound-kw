"""The news adapter's citation rules: body links and attribution phrases (Requirements 17.1-17.10)."""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from tracehound.adapters.base import CitationContext
from tracehound.adapters.news import NewsAdapter, is_non_citation
from tracehound.analyse.citations import SourceNameMatcher, find_all_citations
from tracehound.collect.extract_html import extract_html
from tracehound.collect.fetch import FetchResult
from tracehound.collect.records import Candidate, ExtractedDocument, Link
from tracehound.config import CitedSourceName, PrimarySettings, Window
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


FURNITURE = Path(__file__).resolve().parents[2] / "fixtures" / "news" / "article-furniture.html"


def test_only_body_links_are_kept_and_furniture_is_dropped():
    """Links come from the article body only; nav, footer and share links are not citations; an X post is kept
    (Requirement 17.1)."""
    url = "https://exampledaily.test/news/2025/03/02/ferry"
    fetched = FetchResult(url=url, final_url=url, status=200, content_type="text/html",
                          body=FURNITURE.read_bytes(), from_cache=False, outcome="ok", reason="HTTP 200")
    page = extract_html(fetched, Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 7)), [])
    candidate = Candidate(source="dailytest", url=url, canonical_url=url, listed_date=None, listed_title=None,
                          method="news_sitemap", listing_url=None, payload_path=None, found_by="listing")
    doc = NewsAdapter._document(candidate, PROFILES["dailytest"], page, 100)
    hrefs = [c.href for c in NEWS.find_citations(doc, ctx()) if c.kind == "link"]
    assert hrefs == ["https://records.test/minutes/2025-03-02", "https://x.com/orlofenwick/status/1234567890"]


@pytest.mark.parametrize("href", [
    "https://foxnews.onelink.me/xLDS?pid=AppArticleLink", "https://onelink.to/abc",
    "https://apps.apple.com/us/app/x/id1", "https://itunes.apple.com/app/id1",
    "https://play.google.com/store/apps/details?id=x",
    "https://twitter.com/intent/tweet?text=x", "https://x.com/intent/post?url=x", "https://twitter.com/share?url=x",
    "https://www.facebook.com/sharer/sharer.php?u=x", "https://www.facebook.com/sharer.php?u=x",
    "https://www.facebook.com/dialog/share?href=x", "https://www.linkedin.com/shareArticle?url=x",
    "https://www.linkedin.com/sharing/share-offsite/?url=x", "https://www.reddit.com/submit?url=x",
    "https://wa.me/?text=x", "https://api.whatsapp.com/send?text=x", "https://www.pinterest.com/pin/create/button/",
    "mailto:desk@example.test", "https://www.google.com/search?q=x", "https://www.google.com/",
    "https://google.com", "https://www.bing.com/search?q=x", "https://news.google.com/topics/abc",
    "https://news.google.com/", "https://t.co/abc", "https://bit.ly/abc", "https://ow.ly/abc",
    "https://buff.ly/abc",
])
def test_non_citation_targets_are_dropped(href):
    """App, share, search and shortener links are never link citations (Requirement 17.1)."""
    assert is_non_citation(href)
    assert NEWS.find_citations(story("Headline", "One.", links=(Link(href, "x", 1),)), ctx()) == []


@pytest.mark.parametrize("href", [
    "https://x.com/someone/status/1", "https://twitter.com/someone/status/2", "https://www.google.com/about/x",
    "https://www.facebook.com/someone/posts/3", "https://examplewire.test/intent", "https://www.reuters.com/",
])
def test_real_targets_are_kept(href):
    """Posts and ordinary pages stay link citations (Requirement 17.1)."""
    assert not is_non_citation(href)
