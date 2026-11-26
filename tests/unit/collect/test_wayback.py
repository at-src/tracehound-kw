"""Tests for the opt-in archive fallback (Requirements 7.15, 48.2-48.10)."""

from __future__ import annotations

import dataclasses
import datetime
import json
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from tests.fakes.transport import FakeClock, FakeTransport, Request, response
from tracehound.adapters.base import Unreadable
from tracehound.adapters.news import NewsAdapter
from tracehound.collect.fetch import Fetcher, FetchResult, user_agent
from tracehound.collect.records import Candidate, KnownDocuments
from tracehound.collect.wayback import CAP_NOTE, BudgetBook, fallback_applies, literal_prefix
from tracehound.config import CollectSettings, RelevanceSettings, Subject, Window
from tracehound.profiles import load_profiles

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "news"
SITE = "https://exampledaily.test"
WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 7))
SUBJECT = Subject("Orlo Fenwick", ("Fenwick",))
NEWS = NewsAdapter()
ON = CollectSettings(archive_fallback=True)
WAYBACK_HOSTS = ("web.archive.org", "archive.org")
ROBOTS = b"User-agent: *\nDisallow: /news/2025/03/09/\nDisallow: /hidden-feed.rss\n"
CDX_HEADER = ["urlkey", "timestamp", "original", "mimetype", "statuscode", "digest", "length"]


@pytest.fixture(scope="module")
def profile():
    return load_profiles(FIXTURES)["exampledaily"]


class WaybackTransport(FakeTransport):
    """Answers synthetic CDX JSON, availability JSON and capture bodies; everything else from ``replies``."""

    def __init__(self, clock, replies, *, cdx=None, available=None, captures=None) -> None:
        super().__init__(clock, {u: [r] for u, r in replies.items()})
        self.cdx = cdx or {}                # (url, prefix?) -> [(timestamp, original)]
        self.available = available or {}    # url -> timestamp
        self.captures = captures or {}      # (timestamp, original) -> body

    def get(self, url, *, headers, max_bytes, max_redirects, timeout):  # noqa: ANN001, ANN201
        parts = urlsplit(url)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if parts.hostname == "web.archive.org" and parts.path == "/cdx/search/cdx":
            self.requests.append(_request(self, url, headers, max_bytes))
            rows = self.cdx.get((query["url"], query.get("matchType") == "prefix"), [])
            body = [CDX_HEADER] + [["k", ts, orig, "text/html", "200", f"D{ts}{orig}", "1"] for ts, orig in rows]
            return response(200, json.dumps(body if rows else []).encode(), {"Content-Type": "application/json"},
                            url=url)
        if parts.hostname == "archive.org" and parts.path == "/wayback/available":
            self.requests.append(_request(self, url, headers, max_bytes))
            ts = self.available.get(query["url"])
            snap = {"closest": {"available": True, "status": "200", "timestamp": ts,
                                "url": f"http://web.archive.org/web/{ts}/{query['url']}"}} if ts else {}
            return response(200, json.dumps({"archived_snapshots": snap}).encode(),
                            {"Content-Type": "application/json"}, url=url)
        if parts.hostname == "web.archive.org" and parts.path.startswith("/web/"):
            self.requests.append(_request(self, url, headers, max_bytes))
            ts, original = url.split("/web/", 1)[1].split("id_/", 1)
            body = self.captures.get((ts, original))
            return response(200, body, url=url) if body is not None else response(404, b"", url=url)
        return super().get(url, headers=headers, max_bytes=max_bytes, max_redirects=max_redirects, timeout=timeout)

    def wayback_urls(self) -> list[str]:
        return [unquote(u) for u in self.urls() if urlsplit(u).hostname in WAYBACK_HOSTS
                and not u.endswith("/robots.txt")]


def _request(transport, url, headers, max_bytes):  # noqa: ANN001, ANN202
    return Request(url, dict(headers), transport.clock.now(), max_bytes)


def make(tmp_path, replies, settings=ON, **wayback):
    clock = FakeClock()
    transport = WaybackTransport(clock, {f"{SITE}/robots.txt": response(200, ROBOTS), **replies}, **wayback)
    return Fetcher(settings, tmp_path / "cache", 1, clock=clock, transport=transport), transport


def candidate(url, listed_date=None) -> Candidate:
    return Candidate(source="exampledaily", url=url, canonical_url=url, listed_date=listed_date, listed_title=None,
                     method="rss", listing_url=f"{SITE}/feed.rss", payload_path=None, found_by="listing")


def with_rss(profile, *feeds):
    section = {"discovery": {"rss": list(feeds),
                             "article_url_pattern": profile.adapter_section["discovery"]["article_url_pattern"]}}
    return dataclasses.replace(profile, adapter_section=section)


def discover(profile, fetcher, settings=ON):
    return NEWS.discover(profile, WINDOW, SUBJECT, settings, RelevanceSettings(listing_prefilter=False), {},
                         fetcher, KnownDocuments())


ARTICLE = f"{SITE}/news/2025/03/02/fenwick-opens-bridge"
FULL = (FIXTURES / "article-full.html").read_bytes()


# ---------------------------------------------------------------------------


def _fr(outcome, status=None, via_archive=False):
    return dataclasses.replace(FetchResult.missing("https://x.test/", outcome, ""), status=status,
                               via_archive=via_archive)


@pytest.mark.parametrize("result, settings, expected", [
    (_fr("http_error", 404), ON, True), (_fr("http_error", 410), ON, True), (_fr("http_error", 403), ON, False),
    (_fr("http_error", 500), ON, True), (_fr("http_error", 599), ON, True), (_fr("timeout"), ON, True),
    (_fr("http_error", 400), ON, False), (_fr("http_error", 429), ON, False),
    *[(_fr(o, 200), ON, False) for o in ("paywall", "login", "bot_check", "robots", "too_large",
                                         "too_many_redirects", "budget", "network", "offline_miss")],
    (_fr("http_error", 404), CollectSettings(), False), (_fr("http_error", 404, via_archive=True), ON, False),
])
def test_fallback_applies(result, settings, expected):
    """Requirements 48.2, 48.4, 48.5: only timeouts and 404, 410 or 5xx; never 403 or another access control,
    and never when off."""
    assert fallback_applies(result, settings) is expected


def test_literal_prefix():
    """Requirement 48.3: the CDX prefix is the literal start of the article URL pattern."""
    assert literal_prefix(r"^https://exampledaily\.test/(news|video)/\d{4}/") == "https://exampledaily.test/"
    assert literal_prefix(r"/news/\d{4}/") == "/news/"
    assert literal_prefix(r"/newsx?/") == "/news"
    assert literal_prefix(r"^/a/|^/b/") == ""


def test_off_makes_no_wayback_requests(tmp_path, profile):
    """Requirements 7.15, 48.2: with the fallback off no Wayback host is requested and documents are direct."""
    off = CollectSettings()
    fetcher, transport = make(tmp_path, {f"{SITE}/missing.rss": response(404, b""), ARTICLE: response(404, b""),
                                         f"{SITE}/news/2025/03/03/ok": response(200, FULL)},
                              settings=off, available={ARTICLE: "20250303000000"})
    result = discover(with_rss(profile, f"{SITE}/missing.rss"), fetcher, off)
    assert [m.method for m in result.methods] == ["rss"]
    missing = NEWS.read(candidate(ARTICLE), profile, WINDOW, fetcher)
    assert isinstance(missing, Unreadable) and not missing.archive_missed
    assert NEWS.read(candidate(f"{SITE}/news/2025/03/03/ok"), profile, WINDOW, fetcher).access == "direct"
    assert transport.wayback_urls() == []


def test_404_page_read_from_capture(tmp_path, profile):
    """Requirements 48.2, 48.6, 48.8: archived document keeps the original URL; date from the page metadata;
    the same user agent on every request."""
    fetcher, transport = make(tmp_path, {ARTICLE: response(404, b"")}, available={ARTICLE: "20250305120000"},
                              captures={("20250305120000", ARTICLE): FULL})
    doc = NEWS.read(candidate(ARTICLE, datetime.date(2025, 3, 2)), profile, WINDOW, fetcher)
    assert not isinstance(doc, Unreadable), doc
    assert (doc.access, doc.url, doc.canonical_url) == ("archived", ARTICLE, ARTICLE)
    assert (doc.date, doc.date_estimated) == ("2025-03-02", False)
    assert "Fenwick" in doc.text
    assert any(u.startswith("https://web.archive.org/web/20250305120000id_/") for u in transport.wayback_urls())
    assert {r.headers["User-Agent"] for r in transport.requests} == {user_agent()}


def test_no_capture_and_access_controls(tmp_path, profile):
    """Requirements 48.4, 48.5, 48.7: no capture gives archive_missed with the direct reason; paywall, login and
    bot-check pages are never looked up; a capture showing a CAPTCHA or paywall is missing with that reason."""
    gone, captcha, paywall = (f"{SITE}/news/2025/03/0{d}/{s}" for d, s in ((3, "gone"), (4, "captcha"), (5, "pay")))
    blocked = {f"{SITE}/news/2025/03/06/{s}": (r, reason) for s, r, reason in (
        ("paywalled", response(200, b"<html><body><p>Subscribe to keep reading.</p></body></html>"), "paywall"),
        ("login", response(401, b""), "login"),
        ("robot", response(200, b'<html><body><div class="g-recaptcha"></div></body></html>'), "bot_check"))}
    replies = {gone: response(404, b""), captcha: response(503, b""), paywall: response(410, b""),
               **{u: r for u, (r, _) in blocked.items()}}
    fetcher, transport = make(tmp_path, replies, available={captcha: "20250304000000", paywall: "20250305000000"},
                              captures={("20250304000000", captcha): b'<html><form id="captcha"></form></html>',
                                        ("20250305000000", paywall): b"<p>Subscribe to keep reading now</p>"})

    missed = NEWS.read(candidate(gone), profile, WINDOW, fetcher)
    assert (missed.reason, missed.archive_missed) == ("http_error", True)
    for url, reason in ((captcha, "bot_check"), (paywall, "paywall")):
        result = NEWS.read(candidate(url), profile, WINDOW, fetcher)
        assert isinstance(result, Unreadable) and (result.reason, result.archive_missed) == (reason, True)
        assert result.fetch_result.body is None
    before = len(transport.wayback_urls())
    for url, (_, reason) in blocked.items():
        result = NEWS.read(candidate(url), profile, WINDOW, fetcher)
        assert isinstance(result, Unreadable) and (result.reason, result.archive_missed) == (reason, False)
    assert len(transport.wayback_urls()) == before


def test_listing_capture_read_as_listing(tmp_path, profile):
    """Requirements 48.2, 48.3: a 404 feed is read from its capture; candidates are marked wayback and archived."""
    feed = f"{SITE}/missing.rss"
    fetcher, _ = make(tmp_path, {feed: response(404, b"")}, cdx={(feed, False): [("20250306000000", feed)]},
                      captures={("20250306000000", feed): (FIXTURES / "feed.rss").read_bytes()})
    result = discover(with_rss(profile, feed), fetcher)
    wayback = result.methods[-1]
    assert wayback.method == "wayback" and wayback.candidates_added == 2
    assert {(c.method, c.access) for c in result.candidates} == {("wayback", "archived")}
    assert f"{SITE}/news/2025/03/06/fenwick-visits-harbour" in {c.url for c in result.candidates}


def test_prefix_listing_and_robots_never_named(tmp_path, profile):
    """Requirements 7.15, 48.3, 48.10: without listing captures a CDX prefix query lists archived articles;
    robots-disallowed listings and pages are never named in a Wayback request and read as robots."""
    feed, hidden = f"{SITE}/missing.rss", f"{SITE}/hidden-feed.rss"
    disallowed, allowed = f"{SITE}/news/2025/03/09/blocked", f"{SITE}/news/2025/03/04/kept"
    fetcher, transport = make(tmp_path, {feed: response(404, b"")},
                              cdx={(f"{SITE}/", True): [("20250304000000", allowed), ("20250305000000", disallowed),
                                                         ("20250305000000", f"{SITE}/about")]},
                              available={disallowed: "20250305000000"})
    result = discover(with_rss(profile, hidden, feed), fetcher)
    assert {c.url for c in result.candidates} == {allowed, disallowed}
    blocked = next(c for c in result.candidates if c.url == disallowed)
    read = NEWS.read(blocked, profile, WINDOW, fetcher)
    assert isinstance(read, Unreadable) and (read.reason, read.archive_missed) == ("robots", False)
    named = " ".join(transport.wayback_urls())
    assert "/news/2025/03/09/" not in named and "hidden-feed" not in named
    assert all(not u.startswith((disallowed, hidden)) for u in transport.urls())
    assert any("matchType=prefix" in u for u in transport.wayback_urls())


def test_budget_cap(tmp_path, profile):
    """Requirement 48.9: archive requests stop at the per-source cap, shared by discovery and reads, and the
    cap is noted."""
    settings = dataclasses.replace(ON, max_archive_requests_per_source=1)
    feed = f"{SITE}/missing.rss"
    pages = [f"{SITE}/news/2025/03/0{d}/gone" for d in (2, 3)]
    fetcher, transport = make(tmp_path, {feed: response(404, b""), **{p: response(404, b"") for p in pages}},
                              settings=settings)
    result = discover(with_rss(profile, feed), fetcher, settings)
    assert CAP_NOTE in result.methods[-1].notes
    assert len(transport.wayback_urls()) == 1
    for page in pages:
        read = NEWS.read(candidate(page), profile, WINDOW, fetcher)
        assert (read.reason, read.archive_missed) == ("http_error", True)
    assert len(transport.wayback_urls()) == 1


def test_off_profile_pages_never_looked_up(tmp_path, profile):
    """Requirement 48.4: a page whose host is not one of the profile's own domains (a seed or upstream page,
    or one under the domain-less seeds profile) is never looked up, even with a 404 and the fallback on;
    a www. variant of the profile's own domain still is."""
    from tracehound.adapters.news_seeds import SEEDS_PROFILE  # noqa: PLC0415

    elsewhere = "https://elsewhere.test/news/2025/03/02/fenwick"
    own = "https://www.exampledaily.test:8443/news/2025/03/02/own"
    fetcher, transport = make(tmp_path, {elsewhere: response(404, b""), own: response(404, b"")},
                              available={elsewhere: "20250303000000", own: "20250303000000"})
    for page_profile in (profile, SEEDS_PROFILE):
        read = NEWS.read(candidate(elsewhere), page_profile, WINDOW, fetcher)
        assert isinstance(read, Unreadable) and (read.reason, read.archive_missed) == ("http_error", False)
    assert transport.wayback_urls() == []
    NEWS.read(candidate(own), profile, WINDOW, fetcher)
    assert transport.wayback_urls() != []


def test_budgets_belong_to_one_collect_run(tmp_path, profile):
    """Requirement 48.9: two collect runs in one process (same profile, same generation) never share an
    archive budget; within a run the fetcher's book holds one budget per (profile, generation)."""
    settings = dataclasses.replace(ON, max_archive_requests_per_source=1)
    page = f"{SITE}/news/2025/03/02/gone"
    used = []
    for run in ("first", "second"):
        fetcher, transport = make(tmp_path / run, {page: response(404, b"")}, settings=settings)
        fetcher.archive_budgets = BudgetBook()          # what collect() does at the start of every call
        NEWS.read(candidate(page), profile, WINDOW, fetcher)
        used.append(len(transport.wayback_urls()))
        book = fetcher.archive_budgets
        assert book.get(profile.key, 1, settings) is book.get(profile.key, 1, settings)
        assert book.get(profile.key, 1, settings).exhausted
    assert used == [1, 1]
