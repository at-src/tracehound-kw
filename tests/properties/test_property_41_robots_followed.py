"""Property 41: robots.txt is followed (Requirements 48.1, 48.2)."""

from __future__ import annotations

import datetime
import tempfile
import urllib.robotparser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from hypothesis import given, settings
from hypothesis import strategies as st

from tests.fakes.transport import FakeClock, response
from tests.fakes.wayback import SiteTransport, article, html_listing, news_sitemap, rss, wayback_targets
from tracehound.adapters.base import Unreadable
from tracehound.adapters.news import NewsAdapter
from tracehound.adapters.news_seeds import read_seeds
from tracehound.collect.fetch import Fetcher, TransportTimeout, user_agent
from tracehound.collect.records import KnownDocuments
from tracehound.collect.wayback import reset_budgets
from tracehound.config import CollectSettings, PrimarySettings, RelevanceSettings, SeedSettings, Subject, Window
from tracehound.profiles import AccessNotes, SourceProfile

SITE = "https://src.test"
HOST = "src.test"
WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 7))
SUBJECT = Subject("Harbour Board")
ARTICLES = tuple(f"{SITE}{p}" for p in ("/news/a/1", "/news/a/2", "/news/b/1", "/news/b/2", "/other/1",
                                        "/other/2"))
EXTERNAL = "https://ext.test/post"
LISTINGS = {"sitemap": f"{SITE}/sitemap.xml", "rss": f"{SITE}/feed.rss", "topic": f"{SITE}/topics/t"}
SEARCH = f"{SITE}/search?q={{query}}&page={{page}}"
ROBOT_PATHS = ("/", "/news/", "/news/a/", "/news/b/1", "/other/", "/search", "/feed.rss", "/sitemap.xml",
               "/topics/")
FAILURES = st.sampled_from([None, None, 404, 503, "timeout"])
PROFILE = SourceProfile(
    key="src", name="Src", adapter="news", kind="newspaper", region=None, domains=(HOST,), aliases=(),
    access=AccessNotes("open", min_interval_seconds=1.0),
    adapter_section={"discovery": {"news_sitemap": [LISTINGS["sitemap"]], "rss": [LISTINGS["rss"]],
                                   "topic_pages": [LISTINGS["topic"]], "site_search": [SEARCH],
                                   "article_url_pattern": r"^https://src\.test/(news|other)/"}})


def robots_text(rules) -> str:  # noqa: ANN001
    groups: dict[str, list[str]] = {}
    for agent, directive, path in rules:
        groups.setdefault(agent, []).append(f"{directive}: {path}")
    return "".join(f"User-agent: {agent}\n" + "\n".join(lines) + "\n\n" for agent, lines in groups.items())


def failing(kind):  # noqa: ANN001, ANN201
    if kind == "timeout":
        return TransportTimeout("timed out")
    return response(kind, b"error")


# tracehound-v1 Property 41: robots.txt is followed
@settings(max_examples=100, deadline=None)
@given(
    rules=st.lists(st.tuples(st.sampled_from(["*", "tracehound"]), st.sampled_from(["Disallow", "Allow"]),
                             st.sampled_from(ROBOT_PATHS)), max_size=6),
    fallback=st.booleans(),
    page_fail=st.fixed_dictionaries({u: FAILURES for u in ARTICLES}),
    listing_fail=st.fixed_dictionaries({k: FAILURES for k in (*LISTINGS, "search")}),
    listed=st.fixed_dictionaries({k: st.sets(st.sampled_from(ARTICLES)) for k in (*LISTINGS, "search")}),
    links=st.fixed_dictionaries({u: st.sets(st.sampled_from((*ARTICLES, EXTERNAL)), max_size=3)
                                 for u in ARTICLES}),
    seeds=st.sets(st.sampled_from((*ARTICLES, EXTERNAL)), max_size=3),
    archived=st.sets(st.sampled_from((*ARTICLES, *LISTINGS.values()))),
)
def test_property_41_robots_followed(rules, fallback, page_fail, listing_fail, listed, links, seeds, archived):
    """Requirements 48.1, 48.2: no request to the source names a URL its robots.txt disallows, no Wayback
    request names a disallowed URL or prefix, and every disallowed URL that was reached is recorded with
    outcome robots, with the archive fallback on or off."""
    robots = robots_text(rules)
    ua = user_agent()
    oracle = urllib.robotparser.RobotFileParser()
    oracle.parse(robots.splitlines())

    def disallowed(url: str) -> bool:
        return urlsplit(url).hostname == HOST and not oracle.can_fetch(ua, url)

    bodies = {LISTINGS["sitemap"]: news_sitemap(sorted(listed["sitemap"])),
              LISTINGS["rss"]: rss(sorted(listed["rss"])),
              LISTINGS["topic"]: html_listing(sorted(listed["topic"]))}
    bodies |= {u: article(f"Harbour Board story {i}", "2025-03-03", sorted(links[u])) for i, u in enumerate(ARTICLES)}
    fails = {LISTINGS[k]: listing_fail[k] for k in LISTINGS} | page_fail

    def site(url: str):  # noqa: ANN202
        parts = urlsplit(url)
        if parts.hostname != HOST:
            return None
        if parts.path == "/robots.txt":
            return response(200, robots.encode(), {"Content-Type": "text/plain"}, url=url)
        if parts.path == "/search":
            if listing_fail["search"] is not None:
                return failing(listing_fail["search"])
            page = parse_qs(parts.query).get("page", ["1"])[0]
            return response(200, html_listing(sorted(listed["search"]) if page == "1" else []), url=url)
        key = f"{SITE}{parts.path}"
        if fails.get(key) is not None:
            return failing(fails[key])
        return response(200, bodies[key], url=url) if key in bodies else response(404, b"", url=url)

    reset_budgets()
    clock = FakeClock()
    transport = SiteTransport(clock, site=site, archived={u: bodies[u] for u in archived})
    collect_settings = CollectSettings(archive_fallback=fallback, max_retries=1)
    adapter = NewsAdapter()
    with tempfile.TemporaryDirectory() as tmp:
        fetcher = Fetcher(collect_settings, Path(tmp), ua, 1, clock=clock, transport=transport)
        found = adapter.discover(PROFILE, WINDOW, SUBJECT, collect_settings, RelevanceSettings(listing_prefilter=False),
                                 {}, fetcher, KnownDocuments())
        reads = [(c, adapter.read(c, PROFILE, WINDOW, fetcher)) for c in found.candidates]
        docs, outcomes, _ = read_seeds(SeedSettings(urls=tuple(sorted(seeds))), {"src": PROFILE}, PrimarySettings(),
                                       WINDOW, fetcher, adapter)
    reset_budgets()

    for request in transport.requests:
        if urlsplit(request.url).path != "/robots.txt":
            assert not disallowed(request.url), f"requested a disallowed URL: {request.url}"
        for target in wayback_targets(request.url):
            assert not disallowed(target), f"Wayback request names a disallowed URL: {request.url}"

    for failure in found.listing_failures:
        if disallowed(failure.url):
            assert failure.outcome == "robots"
    for candidate, result in reads:
        if disallowed(candidate.url):
            assert isinstance(result, Unreadable) and result.reason == "robots"
    assert not any(disallowed(d.canonical_url) for d in docs)
    for outcome in outcomes:
        if disallowed(outcome.canonical_url):
            assert outcome.outcome == "missing:robots"
        for missing in outcome.missing_pages:
            assert (missing["reason"] == "robots") == disallowed(missing["url"])
