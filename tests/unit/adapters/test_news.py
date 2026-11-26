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


_DOC = None


def _make_doc():
    from tracehound.collect.records import ExtractedDocument  # noqa: PLC0415

    return ExtractedDocument(
        id="d-0", source="exampledaily", profile="exampledaily", url=f"{SITE}/x", canonical_url=f"{SITE}/x",
        external_ids=(), headline="", headline_rebuilt=False, summary="", authors=(), venue=None,
        published_at=None, date=None, date_estimated=False, type="story", found_by="listing", access="direct",
        text="", sentences=(), links=(), references=(), text_status="full")


_DOC = _make_doc()
