"""Tests for the news adapter (Requirements 5.3, 9.3, 10.5, 14.3, 14.5, 15.1-15.11, 16.1-16.8, 48.7)."""

from __future__ import annotations

import copy
import dataclasses
import datetime
import tomllib
from pathlib import Path

import pytest

from tests.fakes.transport import FakeClock, FakeTransport, response
from tracehound.adapters.base import Unreadable, check_adapter, get_adapter
from tracehound.adapters.news import NewsAdapter, media_rule, normalise_headline
from tracehound.collect.fetch import Fetcher, user_agent
from tracehound.collect.records import Candidate, KnownDocuments, doc_id
from tracehound.config import CollectSettings, RelevanceSettings, Subject, Window
from tracehound.profiles import load_profiles

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "news"
SITE = "https://exampledaily.test"
WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 7))
SUBJECT = Subject("Orlo Fenwick", ("Fenwick",))
NEWS = NewsAdapter()


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def raw_profile() -> dict:
    return tomllib.loads((FIXTURES / "exampledaily.toml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def profile():
    return load_profiles(FIXTURES)["exampledaily"]


def site_replies(robots: bytes = b"User-agent: *\nDisallow: /search?q=Fenwick\n") -> dict:
    xml = {"Content-Type": "application/xml"}
    return {
        f"{SITE}/robots.txt": response(200, robots),
        f"{SITE}/news-sitemap.xml": response(200, fixture("news-sitemap.xml"), xml),
        f"{SITE}/sitemap-index.xml": response(200, fixture("sitemap-index.xml"), xml),
        f"{SITE}/sitemaps/2025-03.xml": response(200, fixture("sitemap-child.xml"), xml),
        f"{SITE}/feed.rss": response(200, fixture("feed.rss"), xml),
        f"{SITE}/topics/fenwick": response(200, fixture("topic.html")),
        f"{SITE}/archive/2025/03/01": response(200, fixture("archive.html")),
        f"{SITE}/search?q=Orlo+Fenwick&page=1": response(200, fixture("search.html")),
    }


def make(tmp_path, replies=None, settings=CollectSettings()):
    clock = FakeClock()
    transport = FakeTransport(clock, {u: [r] for u, r in (replies if replies is not None else site_replies()).items()})
    return Fetcher(settings, tmp_path / "cache", user_agent(), 1, clock=clock, transport=transport), transport


def discover(profile, fetcher, *, settings=CollectSettings(), known=KnownDocuments(),
             relevance=RelevanceSettings()):
    return NEWS.discover(profile, WINDOW, SUBJECT, settings, relevance, {}, fetcher, known)


def slug(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[1]


# ---------------------------------------------------------------------------
# Declaration, profile and settings checks
# ---------------------------------------------------------------------------


def test_adapter_is_registered_and_passes_checks():
    """Requirement 5.3: the news adapter is registered by entry point and passes registration checks."""
    assert check_adapter(NEWS) == []
    assert isinstance(get_adapter("news"), NewsAdapter)
    assert {"tone", "language", "citations"} <= NEWS.analyses
    assert [t.name for t in NEWS.document_types if not t.counted] == ["primary"]
    assert NEWS.check_settings({}) == [] and NEWS.check_settings({"x": 1})[0].startswith("x:")


def _set(path: str, value):
    def change(raw):
        table = raw
        *parents, last = path.split(".")
        for part in parents:
            table = table.setdefault(part, {})
        if value is _DELETE:
            table.pop(last, None)
        else:
            table[last] = value
        return raw
    return change


_DELETE = object()


@pytest.mark.parametrize("change, field", [
    (_set("kind", "blog"), "kind"),
    (_set("domains", []), "domains"),
    (_set("discovery.article_url_pattern", "(unclosed"), "discovery.article_url_pattern"),
    (lambda raw: {**raw, "discovery": {"rss": []}}, "discovery"),
    (_set("discovery.site_search", ["https://exampledaily.test/search?page={page}"]), "discovery.site_search"),
    (_set("discovery.site_search", ["https://elsewhere.test/search?q={query}"]), "discovery.site_search"),
    (_set("discovery.rss", "https://exampledaily.test/feed.rss"), "discovery.rss"),
    (_set("discovery.article_url_pattern", _DELETE), "discovery.article_url_pattern"),
    (_set("types.video", "/video/"), "types.video"),
    (_set("types.gallery", ["/g/"]), "types.gallery"),
    (_set("extraction.favor_precision", "yes"), "extraction.favor_precision"),
    (_set("extraction.drop_selectors", [1]), "extraction.drop_selectors"),
    (_set("access.paywall_markers", "subscribe"), "access.paywall_markers"),
])
def test_profile_check_problems(change, field):
    """Requirements 14.3, 14.5: each invalid news field is reported with its field name."""
    assert NEWS.check_profile(raw_profile(), FIXTURES / "exampledaily.toml") == []
    problems = NEWS.check_profile(change(copy.deepcopy(raw_profile())), FIXTURES / "exampledaily.toml")
    assert any(p.startswith(f"{field}:") for p in problems), problems


def test_media_rule_collapses_into_same_source_story(profile):
    """Requirement 9.3: a video with the same normalised headline from the same source is a copy of the story."""
    def doc(id_, type_, headline, source="exampledaily"):
        return dataclasses.replace(_DOC, id=id_, type=type_, headline=headline, source=source)
    kept = {"d-1": doc("d-1", "story", "Fenwick opens bridge!"), "d-2": doc("d-2", "story", "Other")}
    assert normalise_headline("  Fenwick: opens   BRIDGE! ") == "fenwick opens bridge"
    assert media_rule(doc("d-3", "video", "fenwick opens bridge"), kept) == "d-1"
    assert media_rule(doc("d-4", "story", "fenwick opens bridge"), kept) is None
    assert media_rule(doc("d-5", "podcast", "fenwick opens bridge", "other"), kept) is None
    assert NEWS.dedup_rules() == [media_rule]
    row = NEWS.source_for(kept["d-1"], profile)
    assert row == {"key": "exampledaily", "name": "Example Daily", "region": "Testland", "kind": "newspaper",
                   "in_corpus": True, "access_status": "open", "access_note": "synthetic test outlet"}


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def test_discovery_methods_window_prefilter_and_counts(tmp_path, profile):
    """Requirements 15.1-15.9, 8.3, 8.7: profile order, strict window, prefilter with topic and search exempt,
    off-domain entries ignored, robots-disallowed search pages not requested, counts add up."""
    fetcher, transport = make(tmp_path)
    result = discover(profile, fetcher)
    assert [m.method for m in result.methods] == ["news_sitemap", "sitemap_index", "rss", "topic_pages",
                                                  "archive_pages", "site_search"]
    by_slug = {slug(c.canonical_url): c for c in result.candidates}
    assert set(by_slug) == {"fenwick-opens-bridge", "council-backs-plan", "fenwick-answers-questions",
                            "fenwick-visits-harbour", "harbour-dredging-begins", "fenwick-sworn-in",
                            "budget-vote-delayed", "ferry-timetable-changes"}
    assert (result.skipped_window, result.skipped_prefilter, result.skipped_known, result.skipped_cap) == (1, 3, 0, 0)
    unique = sum(m.entries_seen for m in result.methods)
    assert unique == 12 == len(result.candidates) + 1 + 3
    assert by_slug["council-backs-plan"].canonical_url == f"{SITE}/news/2025/03/04/council-backs-plan"
    assert by_slug["council-backs-plan"].listed_date is None
    assert by_slug["fenwick-visits-harbour"].listed_date == datetime.date(2025, 3, 7)
    assert {by_slug[s].found_by for s in ("budget-vote-delayed", "ferry-timetable-changes")} == {"search"}
    assert by_slug["harbour-dredging-begins"].found_by == "listing"
    dated = [c.listed_date is not None for c in result.candidates]
    assert dated == sorted(dated, reverse=True)  # undated candidates sort last
    keys = [(c.listed_date or datetime.date.max, c.canonical_url) for c in result.candidates]
    assert keys == sorted(keys)
    urls = transport.urls()
    assert f"{SITE}/search?q=Orlo+Fenwick&page=2" in urls and f"{SITE}/search?q=Orlo+Fenwick&page=3" not in urls
    assert not any("q=Fenwick" in u for u in urls)
    assert all(u.startswith(SITE) for u in urls)
    assert result.listing_failures == []


def test_discovery_known_caps_and_window_timezone(tmp_path, profile):
    """Requirements 15.7-15.10: known documents skipped unless retried, per-source caps, local dates."""
    known_url = f"{SITE}/news/2025/03/02/fenwick-opens-bridge"
    retry_url = f"{SITE}/news/2025/03/05/fenwick-answers-questions"
    known = KnownDocuments(canonical_urls=frozenset({known_url, retry_url}), retry_ids=frozenset({doc_id(retry_url)}))
    fetcher, _ = make(tmp_path)
    result = discover(profile, fetcher, known=known, settings=CollectSettings(max_pages_per_source=3))
    slugs = [slug(c.canonical_url) for c in result.candidates]
    assert "fenwick-opens-bridge" not in slugs and result.skipped_known == 1 and len(slugs) == 3
    assert result.skipped_cap == 12 - 1 - 3 - 1 - 3
    assert sum(m.entries_seen for m in result.methods) == (len(slugs) + result.skipped_window + result.skipped_prefilter
                                                           + result.skipped_known + result.skipped_cap)

    fetcher, transport = make(tmp_path / "b")
    capped = discover(profile, fetcher, settings=CollectSettings(max_listing_pages_per_source=1))
    assert [u for u in transport.urls() if not u.endswith("robots.txt")] == [f"{SITE}/news-sitemap.xml"]
    assert any(n == "listing cap reached" for m in capped.methods for n in m.notes)

    fetcher, _ = make(tmp_path / "c")
    eastern = NEWS.discover(profile, dataclasses.replace(WINDOW, timezone="America/New_York"), SUBJECT,
                            CollectSettings(), RelevanceSettings(listing_prefilter=False), {}, fetcher, KnownDocuments())
    dates = {slug(c.canonical_url): c.listed_date for c in eastern.candidates}
    assert dates["fenwick-visits-harbour"] == datetime.date(2025, 3, 6)
    assert "weather-turns-cold" in dates


def test_site_search_cap_own_domain_and_failures(tmp_path, profile):
    """Requirements 15.6, 15.11, 8.7: search pages capped, only on the source's domains; failed listings kept."""
    section = {"discovery": {"rss": [f"{SITE}/missing.rss"],
                             "site_search": [f"{SITE}/search?q={{query}}&page={{page}}",
                                             "https://engine.test/?q={query}"],
                             "article_url_pattern": profile.adapter_section["discovery"]["article_url_pattern"]}}
    narrow = dataclasses.replace(profile, adapter_section=section)
    replies = site_replies(robots=b"")
    replies[f"{SITE}/missing.rss"] = response(404, b"")
    replies[f"{SITE}/search?q=Orlo+Fenwick&page=2"] = response(200, fixture("topic.html"))
    fetcher, transport = make(tmp_path, replies)
    result = discover(profile=narrow, fetcher=fetcher, settings=CollectSettings(max_search_pages_per_source=2))
    searched = [u for u in transport.urls() if "search" in u]
    assert searched == [f"{SITE}/search?q=Orlo+Fenwick&page=1", f"{SITE}/search?q=Orlo+Fenwick&page=2"]
    assert not any("engine.test" in u for u in transport.urls())
    assert [m.method for m in result.methods] == ["rss", "site_search"]
    assert any("search page cap reached" in n for n in result.methods[1].notes)
    assert [f.url for f in result.listing_failures] == [f"{SITE}/missing.rss"]
    assert result.methods[0].listings_failed == 1


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def candidate(url: str, listed_date=None, found_by="listing") -> Candidate:
    return Candidate(source="exampledaily", url=url, canonical_url=url, listed_date=listed_date, listed_title=None,
                     method="news_sitemap", listing_url=f"{SITE}/news-sitemap.xml", payload_path=None,
                     found_by=found_by)


def test_read_full_article(tmp_path, profile):
    """Requirements 16.1-16.4, 16.7: metadata, links with sentence index, bylines as printed, no script text."""
    url = f"{SITE}/news/2025/03/02/fenwick-opens-bridge"
    fetcher, _ = make(tmp_path, {url: response(200, fixture("article-full.html"))})
    doc = NEWS.read(candidate(url), profile, WINDOW, fetcher)
    assert doc.headline == "Fenwick opens bridge" and not doc.headline_rebuilt
    assert doc.summary == "Mayor Orlo Fenwick opened the new river bridge on Sunday."
    assert doc.authors == ("Pat Example", "Sam Sample")
    assert (doc.published_at, doc.date, doc.date_estimated) == ("2025-03-02T23:30:00Z", "2025-03-02", False)
    assert doc.canonical_url == url and doc.id == doc_id(url)
    assert doc.type == "story" and doc.text_status == "partial"  # shorter than 600 characters
    assert "document.write" not in doc.text and "newsletter" not in doc.text
    assert doc.sentences[0] == doc.headline
    wire = next(link for link in doc.links if link.href == "https://wire.test/stories/bridge-opening")
    assert wire.anchor_text == "Test Wire" and "Test Wire" in doc.sentences[wire.sentence_index]
    assert f"{SITE}/news/2025/02/20/fenwick-plans-bridge" in {link.href for link in doc.links}

    eastern = NEWS.read(candidate(url), profile, dataclasses.replace(WINDOW, timezone="Asia/Tokyo"), fetcher)
    assert eastern.date == "2025-03-03"


def test_read_bare_article_fallbacks(tmp_path, profile):
    """Requirements 16.5, 16.6, 10.5: estimated date, rebuilt headline, type from URL, full text by length."""
    url = f"{SITE}/video/2025/03/05/fenwick-names-deputy"
    fetcher, _ = make(tmp_path, {url: response(200, fixture("article-bare.html"))},
                      settings=CollectSettings(min_full_text_chars=100))
    doc = NEWS.read(candidate(url), profile, WINDOW, fetcher)
    assert (doc.headline, doc.headline_rebuilt) == ("Fenwick Names Deputy", True)
    assert (doc.date, doc.date_estimated, doc.published_at) == ("2025-03-05", True, None)
    assert doc.type == "video" and doc.text_status == "full"
    assert doc.summary.startswith("Orlo Fenwick named a new deputy")
    listed = NEWS.read(candidate(url, datetime.date(2025, 3, 4)), profile, WINDOW, fetcher)
    assert listed.date == "2025-03-04" and listed.date_estimated
    partial = dataclasses.replace(profile, access=dataclasses.replace(profile.access, status="partial"))
    assert NEWS.read(candidate(url), partial, WINDOW, fetcher).text_status == "partial"


def test_read_unreadable(tmp_path, profile):
    """Requirements 16.8, 48.7: fetch failures, access markers and empty text give Unreadable with the reason."""
    base = f"{SITE}/news/2025/03/0"
    replies = {
        f"{SITE}/robots.txt": response(200, b"User-agent: *\nDisallow: /news/2025/03/09/\n"),
        f"{base}1/empty": response(200, b"<html><body><script>alert('x')</script><div></div></body></html>"),
        f"{base}2/paywalled": response(200, b"<html><body><p>Subscribe to keep reading.</p></body></html>"),
        f"{base}3/gone": response(404, b""),
    }
    fetcher, transport = make(tmp_path, replies)
    cases = {f"{base}1/empty": "empty_text", f"{base}2/paywalled": "paywall", f"{base}3/gone": "http_error",
             f"{SITE}/news/2025/03/09/blocked": "robots"}
    for url, reason in cases.items():
        result = NEWS.read(candidate(url), profile, WINDOW, fetcher)
        assert isinstance(result, Unreadable) and result.reason == reason, (url, result)
        assert (result.fetch_result is None) == (reason in ("robots", "empty_text"))
    assert f"{SITE}/news/2025/03/09/blocked" not in transport.urls()


_DOC = None


def _make_doc():
    from tracehound.collect.records import ExtractedDocument  # noqa: PLC0415

    return ExtractedDocument(
        id="d-0", source="exampledaily", profile="exampledaily", url=f"{SITE}/x", canonical_url=f"{SITE}/x",
        external_ids=(), headline="", headline_rebuilt=False, summary="", authors=(), venue=None,
        published_at=None, date=None, date_estimated=False, type="story", found_by="listing", access="direct",
        text="", sentences=(), links=(), references=(), text_status="full")


_DOC = _make_doc()
