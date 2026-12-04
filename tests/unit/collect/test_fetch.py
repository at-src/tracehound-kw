"""Tests for the polite fetcher (Requirements 7.1-7.10, 7.12-7.14, 37.2, 48.1, 48.6)."""

from __future__ import annotations

import pytest

from tests.fakes.transport import FakeClock, FakeTransport, response
from tracehound.collect.fetch import (AccessMarkers, Fetcher, FetchResult, TooManyRedirects, TransportError,
                                      TransportTimeout, user_agent)
from tracehound.config import CollectSettings

UA = user_agent()
SETTINGS = CollectSettings(default_min_interval_seconds=2.0, max_retries=3, max_response_bytes=100,
                           max_listing_bytes=1000)


def make(tmp_path, replies=None, *, generation=1, offline=False, settings=SETTINGS):
    clock = FakeClock()
    transport = FakeTransport(clock, dict(replies or {}))
    fetcher = Fetcher(settings, tmp_path / "cache", generation, offline=offline, clock=clock,
                      transport=transport)
    return fetcher, transport, clock


def test_user_agent_names_tracehound_and_project(tmp_path):
    """Requirement 7.1: an honest user agent naming tracehound and the project URL; the fetcher takes no other."""
    assert UA.startswith("tracehound/")
    assert UA.endswith("(+https://github.com/at-src/tracehound-kw)")
    assert make(tmp_path)[0].user_agent == UA
    with pytest.raises(TypeError):
        Fetcher(SETTINGS, tmp_path / "cache", "Mozilla/5.0", 1)  # type: ignore[call-arg]


def test_robots_disallow_sends_no_request_and_is_cached(tmp_path):
    """Requirements 7.2, 48.1: a robots-disallowed URL is never requested; the result is cached."""
    robots = {"https://a.test/robots.txt": [response(200, b"User-agent: *\nDisallow: /private/")]}
    fetcher, transport, _ = make(tmp_path, robots)
    assert fetcher.disallowed("https://a.test/private/x")
    result = fetcher.fetch("https://a.test/private/x", kind="page")
    assert (result.outcome, result.reason) == ("robots", "disallowed by robots.txt")
    assert transport.urls() == ["https://a.test/robots.txt"]
    again, transport2, _ = make(tmp_path)
    cached = again.fetch("https://a.test/private/x", kind="page")
    assert cached.outcome == "robots" and cached.from_cache and transport2.requests == []


@pytest.mark.parametrize("reply, outcome, reason", [
    (response(404, b""), "ok", "HTTP 200"), (response(410, b""), "ok", "HTTP 200"),
    (response(401, b""), "robots", "disallowed by robots.txt"),
    (response(403, b""), "robots", "disallowed by robots.txt"),
    (response(500, b""), "robots", "robots.txt unreachable"),
    (response(503, b""), "robots", "robots.txt unreachable"),
    (TransportTimeout("timed out"), "robots", "robots.txt unreachable"),
    (TransportError("connection refused"), "robots", "robots.txt unreachable"),
    (response(200, b"x" * 1000, truncated=True), "robots", "robots.txt unreachable"),
])
def test_robots_status_rules(tmp_path, reply, outcome, reason):
    """Requirement 7.2: robots.txt 404/410 allows all; 401/403 disallows all; a robots.txt that cannot be read
    (5xx after back-off, timeout, network error, too large) disallows all for the run."""
    settings = CollectSettings(max_retries=1)
    fetcher, transport, _ = make(tmp_path, {"https://a.test/robots.txt": [reply]}, settings=settings)
    result = fetcher.fetch("https://a.test/story", kind="page")
    assert (result.outcome, result.reason) == (outcome, reason)
    robots_requests = transport.urls().count("https://a.test/robots.txt")
    assert fetcher.disallowed("https://a.test/story2") is (outcome == "robots")
    fetcher.fetch("https://a.test/story2", kind="page")
    assert transport.urls().count("https://a.test/robots.txt") == robots_requests
    assert ("https://a.test/story2" in transport.urls()) is (outcome == "ok")


def test_crawl_delay_raises_interval_and_hosts_are_independent(tmp_path):
    """Requirements 7.3, 7.4: per-host spacing, raised by Crawl-delay; other hosts are not delayed."""
    robots = {"https://slow.test/robots.txt": [response(200, b"User-agent: tracehound\nCrawl-delay: 10\n")]}
    fetcher, transport, _ = make(tmp_path, robots)
    for url in ("https://slow.test/1", "https://slow.test/2", "https://fast.test/1", "https://fast.test/2"):
        fetcher.fetch(url, kind="page")
    times = {r.url: r.time for r in transport.requests}
    assert times["https://slow.test/2"] - times["https://slow.test/1"] >= 10
    assert times["https://slow.test/1"] - times["https://slow.test/robots.txt"] >= 10
    assert times["https://fast.test/2"] - times["https://fast.test/1"] >= 2
    # fast.test was not held back by slow.test's delay beyond its own spacing
    assert times["https://fast.test/robots.txt"] == times["https://slow.test/2"]


def test_429_retry_after_then_success(tmp_path):
    """Requirement 7.5: back off on 429 using Retry-After, then succeed."""
    url = "https://a.test/s"
    fetcher, transport, clock = make(tmp_path, {url: [response(429, b"", {"Retry-After": "7"}), response(200, b"hi")]})
    result = fetcher.fetch(url, kind="page")
    assert result.outcome == "ok" and result.body == b"hi"
    assert 7 in clock.sleeps
    assert transport.urls().count(url) == 2


def test_503_backoff_capped_and_exhausts_to_http_error(tmp_path):
    """Requirements 7.5, 7.6: exponential back-off capped at 300 s; max_retries+1 requests then http_error."""
    url = "https://a.test/s"
    settings = CollectSettings(default_min_interval_seconds=100.0, max_retries=3)
    fetcher, transport, clock = make(tmp_path, {url: [response(503, b"")]}, settings=settings)
    result = fetcher.fetch(url, kind="page")
    assert result.outcome == "http_error" and result.status == 503
    assert transport.urls().count(url) == settings.max_retries + 1
    backoffs = [s for s in clock.sleeps if s in (100.0, 200.0, 300.0)]
    assert backoffs[-3:] == [100.0, 200.0, 300.0]
    assert max(clock.sleeps) <= 300


@pytest.mark.parametrize("reply", [
    response(429, b"Insufficient budget for today"),
    response(403, b"Your daily budget has been exhausted"),
    response(429, b"", {"X-RateLimit-Remaining": "0"}),
])
def test_budget_answer_stops_host_and_is_not_cached(tmp_path, reply):
    """Requirements 7.7, 37.2: a budget answer stops the host for later URLs and is not cached."""
    fetcher, transport, _ = make(tmp_path, {"https://api.test/1": [reply]})
    assert fetcher.fetch("https://api.test/1", kind="api").outcome == "budget"
    later = fetcher.fetch("https://api.test/2", kind="api")
    assert later.outcome == "budget"
    assert "https://api.test/2" not in transport.urls()
    assert transport.urls().count("https://api.test/1") == 1
    assert not list((tmp_path / "cache").glob("*.meta.json")) or all(
        "api.test/1" not in p.read_text() for p in (tmp_path / "cache").glob("*.meta.json"))


@pytest.mark.parametrize("reply, outcome", [
    (response(200, b"x" * 100, truncated=True), "too_large"),
    (TooManyRedirects("more than 5 redirects"), "too_many_redirects"),
    (TransportTimeout("timed out"), "timeout"),
    (TransportError("connection refused"), "network"),
    (response(401, b""), "login"),
    (response(404, b""), "http_error"),
    (response(403, b"forbidden"), "http_error"),
])
def test_caps_and_errors_are_classified(tmp_path, reply, outcome):
    """Requirements 7.8, 7.9, 7.10: size cap, redirect cap, timeouts and errors are recorded, not raised."""
    url = "https://a.test/s"
    fetcher, _, _ = make(tmp_path, {url: [reply]})
    result = fetcher.fetch(url, kind="page")
    assert result.outcome == outcome and result.body is None


def test_size_cap_depends_on_kind(tmp_path):
    """Requirement 7.8: listings and API answers use max_listing_bytes, pages max_response_bytes."""
    fetcher, transport, _ = make(tmp_path)
    fetcher.fetch("https://a.test/page", kind="page")
    fetcher.fetch("https://a.test/sitemap.xml", kind="listing")
    caps = {r.url: r.max_bytes for r in transport.requests}
    assert caps["https://a.test/page"] == 100 and caps["https://a.test/sitemap.xml"] == 1000


def test_non_http_scheme_is_refused_without_request(tmp_path):
    """Requirement 7.10: only http and https are fetched."""
    fetcher, transport, _ = make(tmp_path)
    result = fetcher.fetch("file:///etc/passwd", kind="page")
    assert (result.outcome, result.reason) == ("network", "scheme not allowed")
    assert transport.requests == []


MARKERS = AccessMarkers(paywall=("Subscribe to continue",), login=("Sign in to read",), bot_check=("Are you human",))


@pytest.mark.parametrize("status, body, outcome", [
    (200, b"<p>SUBSCRIBE TO CONTINUE reading</p>", "paywall"),
    (200, b"<p>Sign in to read</p>", "login"),
    (200, b"<div class='g-recaptcha'></div>", "bot_check"),
    (200, b"<form id=\"captcha-form\"></form>", "bot_check"),
    (200, b"<div class=\"cf-turnstile\"></div>", "bot_check"),
    (200, b"<p>Researchers say CAPTCHA tests and every captcha puzzle annoy readers.</p>", "ok"),
    (403, b"are you human?", "bot_check"),
    (403, b"please solve the captcha", "bot_check"),
])
def test_access_markers_and_never_requested_again(tmp_path, status, body, outcome):
    """Requirements 7.12, 48.6: paywall, login and bot checks (profile markers, or CAPTCHA challenge markers on a
    2xx page, or the word captcha on a 403) are recorded and the URL is never requested again; an article that
    only mentions CAPTCHAs in its text reads ok."""
    url = "https://a.test/s"
    fetcher, transport, _ = make(tmp_path, {url: [response(status, body)]},
                                 settings=CollectSettings(max_response_bytes=1000))
    assert fetcher.fetch(url, kind="page", markers=MARKERS).outcome == outcome
    if outcome == "ok":
        return
    again = fetcher.fetch(url, kind="page", markers=MARKERS)
    assert again.outcome == outcome and again.from_cache
    assert transport.urls().count(url) == 1


def test_offline_hit_and_miss(tmp_path):
    """Requirement 7.13: offline runs read only from the cache; misses are not cached and send nothing."""
    online, _, _ = make(tmp_path)
    online.fetch("https://a.test/s", kind="page")
    offline, transport, _ = make(tmp_path, offline=True)
    hit = offline.fetch("https://a.test/s", kind="page")
    assert hit.outcome == "ok" and hit.from_cache and hit.body == b"<html>page</html>"
    miss = offline.fetch("https://a.test/other", kind="page")
    assert miss == FetchResult.missing("https://a.test/other", "offline_miss", miss.reason)
    assert transport.requests == []
    assert offline.fetch("https://a.test/other", kind="page").outcome == "offline_miss"


def test_listing_cache_is_keyed_per_generation(tmp_path):
    """Requirement 7.14: a new generation refetches listings but reuses cached pages."""
    first, _, _ = make(tmp_path, generation=1)
    first.fetch("https://a.test/sitemap.xml", kind="listing")
    first.fetch("https://a.test/story", kind="page")
    second, transport, _ = make(tmp_path, generation=2)
    assert not second.fetch("https://a.test/sitemap.xml", kind="listing").from_cache
    assert second.fetch("https://a.test/story", kind="page").from_cache
    assert "https://a.test/story" not in transport.urls()
    same, transport3, _ = make(tmp_path, generation=2)
    assert same.fetch("https://a.test/sitemap.xml", kind="listing").from_cache
    assert transport3.requests == []


def test_user_agent_is_identical_on_every_request(tmp_path):
    """Requirements 7.1, 48.1: every request, including robots.txt and retries, carries only the same user agent."""
    url = "https://a.test/s"
    fetcher, transport, _ = make(tmp_path, {url: [response(503, b""), response(200, b"ok")]})
    fetcher.fetch(url, kind="page")
    fetcher.fetch("https://b.test/x", kind="listing")
    assert len(transport.requests) == 5  # two robots.txt, the 503 and its retry, the listing
    assert all(r.headers == {"User-Agent": UA} for r in transport.requests)
