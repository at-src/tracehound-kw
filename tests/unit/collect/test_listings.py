"""Tests for the listing readers (Requirements 8.3, 8.7, 15.1-15.6, 37.2, 37.3)."""

from __future__ import annotations

import datetime
import gzip
from pathlib import Path

import pytest

from tests.fakes.transport import FakeClock, FakeTransport, response
from tracehound.collect.fetch import Fetcher, user_agent
from tracehound.collect.listings import (
    expand_archive_template,
    expand_site_search,
    read_html_listing,
    read_news_sitemap,
    read_rss,
    read_sitemap_index,
)
from tracehound.collect.records import MethodReport
from tracehound.config import CollectSettings, Subject, Window

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "news"
SITE = "https://exampledaily.test"
WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 7))
SETTINGS = CollectSettings(max_listing_bytes=100_000)


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def make(tmp_path, replies, settings=SETTINGS):
    clock = FakeClock()
    transport = FakeTransport(clock, {url: [r] for url, r in replies.items()})
    return Fetcher(settings, tmp_path / "cache", user_agent(), 1, clock=clock, transport=transport), transport


def xml(name: str):
    return response(200, fixture(name), {"Content-Type": "application/xml"})


def test_news_sitemap_entries(tmp_path):
    """Requirement 15.1: loc, publication date and title, namespace-agnostic."""
    fetcher, _ = make(tmp_path, {f"{SITE}/news-sitemap.xml": xml("news-sitemap.xml")})
    report, failures = MethodReport("news_sitemap"), []
    entries = list(read_news_sitemap(fetcher, f"{SITE}/news-sitemap.xml", SETTINGS, report, failures))
    assert [e.title for e in entries][:2] == ["Fenwick opens bridge", "Fenwick plans bridge"]
    assert entries[0].date == datetime.datetime(2025, 3, 2, 9, tzinfo=datetime.timezone.utc)
    assert entries[1].date == datetime.date(2025, 2, 20)
    assert entries[3].date is None
    assert entries[0].new_listing_fetches == 1 and entries[1].new_listing_fetches == 0
    assert (report.listings_tried, report.listings_failed, failures) == (1, 0, [])


def test_sitemap_index_follows_child_and_skips_old_lastmod(tmp_path):
    """Requirement 15.2: children before the window start are skipped; leaf dates come from lastmod."""
    fetcher, transport = make(tmp_path, {f"{SITE}/sitemap-index.xml": xml("sitemap-index.xml"),
                                         f"{SITE}/sitemaps/2025-03.xml": xml("sitemap-child.xml")})
    report = MethodReport("sitemap_index")
    entries = list(read_sitemap_index(fetcher, f"{SITE}/sitemap-index.xml", WINDOW, SETTINGS, report, []))
    assert [e.url.rsplit("/", 1)[1] for e in entries] == ["fenwick-answers-questions", "fenwick-opens-bridge"]
    assert entries[0].date.date() == datetime.date(2025, 3, 5)
    assert entries[0].new_listing_fetches == 2
    assert f"{SITE}/sitemaps/2024-01.xml" not in transport.urls()
    assert report.listings_tried == 2


def test_sitemap_index_depth_limit(tmp_path):
    """Requirement 15.2: child sitemaps beyond max_sitemap_depth are not followed."""
    settings = CollectSettings(max_listing_bytes=100_000, max_sitemap_depth=0)
    fetcher, transport = make(tmp_path, {f"{SITE}/sitemap-index.xml": xml("sitemap-index.xml")}, settings)
    report = MethodReport("sitemap_index")
    assert list(read_sitemap_index(fetcher, f"{SITE}/sitemap-index.xml", WINDOW, settings, report, [])) == []
    assert f"{SITE}/sitemaps/2025-03.xml" not in transport.urls()
    assert any("depth limit" in n for n in report.notes)


@pytest.mark.parametrize("name, expected", [
    ("feed.rss", [("fenwick-visits-harbour", datetime.date(2025, 3, 7)), ("market-report", datetime.date(2025, 3, 6))]),
    ("feed.atom", [("fenwick-names-deputy", datetime.date(2025, 3, 5)), ("fenwick-interview", datetime.date(2025, 3, 5))]),
])
def test_rss_and_atom(tmp_path, name, expected):
    """Requirement 15.3: RSS items and Atom entries give link, date and title."""
    url = f"{SITE}/{name}"
    fetcher, _ = make(tmp_path, {url: xml(name)})
    entries = list(read_rss(fetcher, url, SETTINGS, MethodReport("rss"), []))
    got = [(e.url.rsplit("/", 1)[1], e.date.astimezone(datetime.timezone.utc).date()) for e in entries]
    assert got == expected and all(e.title for e in entries)


def test_html_listing_absolute_matching_links(tmp_path):
    """Requirements 15.4: absolute links matching the pattern, anchor text as title, no date."""
    url = f"{SITE}/topics/fenwick"
    fetcher, _ = make(tmp_path, {url: response(200, fixture("topic.html"))})
    entries = list(read_html_listing(fetcher, url, r"^https://exampledaily\.test/news/\d{4}/", SETTINGS,
                                     MethodReport("topic_pages"), []))
    assert [(e.url, e.title, e.date) for e in entries] == [
        (f"{SITE}/news/2025/03/03/harbour-dredging-begins", "Harbour dredging begins", None),
        (f"{SITE}/news/2025/03/02/fenwick-opens-bridge", "Fenwick opens bridge", None)]


@pytest.mark.parametrize("reply, failed", [
    (response(200, fixture("malformed.xml")), 1),
    (response(200, b"x" * 10, truncated=True), 1),
    (response(200, gzip.compress(b"<urlset>" + b" " * 200_000 + b"</urlset>")), 1),
    (response(500, b""), 1),
    # An external entity is never resolved: the listing parses with no entries.
    (response(200, b"<?xml version='1.0'?><!DOCTYPE x [<!ENTITY e SYSTEM 'file:///etc/passwd'>]>"
                   b"<urlset><url><loc>&e;</loc></url></urlset>"), 0),
])
def test_bad_listings_are_counted_and_never_raise(tmp_path, reply, failed):
    """Requirements 37.2, 37.3: malformed and oversized listings count as failed; entities are not resolved."""
    url = f"{SITE}/news-sitemap.xml"
    fetcher, _ = make(tmp_path, {url: reply})
    report, failures = MethodReport("news_sitemap"), []
    assert list(read_news_sitemap(fetcher, url, SETTINGS, report, failures)) == []
    assert report.listings_failed == failed


def test_failed_fetch_is_kept_and_robots_url_not_requested(tmp_path):
    """Requirements 8.3, 8.7: failed direct reads are kept for the archive; robots-disallowed ones are not sent."""
    robots = response(200, b"User-agent: *\nDisallow: /private/")
    fetcher, transport = make(tmp_path, {f"{SITE}/robots.txt": robots, f"{SITE}/gone.xml": response(404, b"")})
    report, failures = MethodReport("rss"), []
    assert list(read_rss(fetcher, f"{SITE}/gone.xml", SETTINGS, report, failures)) == []
    assert [f.outcome for f in failures] == ["http_error"]
    assert list(read_rss(fetcher, f"{SITE}/private/feed.xml", SETTINGS, report, failures)) == []
    assert f"{SITE}/private/feed.xml" not in transport.urls() and len(failures) == 1
    assert any("robots.txt disallows" in n for n in report.notes)


def test_templates():
    """Requirements 15.5, 15.6: archive days and encoded search terms per page."""
    window = Window(datetime.date(2025, 2, 28), datetime.date(2025, 3, 1))
    assert expand_archive_template("https://a.test/{yyyy}/{mm}/{dd}", window) == [
        "https://a.test/2025/02/28", "https://a.test/2025/03/01"]
    assert expand_archive_template("https://a.test/{yyyy}/{mm}", window) == [
        "https://a.test/2025/02", "https://a.test/2025/03"]
    urls = expand_site_search("https://a.test/s?q={query}&p={page}", Subject("Orlo Fenwick", ("fenwick", "O&F")), 2)
    assert urls == [("Orlo Fenwick", 1, "https://a.test/s?q=Orlo+Fenwick&p=1"),
                    ("Orlo Fenwick", 2, "https://a.test/s?q=Orlo+Fenwick&p=2"),
                    ("fenwick", 1, "https://a.test/s?q=fenwick&p=1"), ("fenwick", 2, "https://a.test/s?q=fenwick&p=2"),
                    ("O&F", 1, "https://a.test/s?q=O%26F&p=1"), ("O&F", 2, "https://a.test/s?q=O%26F&p=2")]
    assert [u for _, _, u in expand_site_search("https://a.test/s?q={query}", Subject("X"), 5)] == [
        "https://a.test/s?q=X"]
