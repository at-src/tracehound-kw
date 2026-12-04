"""Property 10: Automatic profiles respect access rules.

Validates: Requirements 11.4, 11.5.
"""

# more-adapters Property 10: Automatic profiles respect access rules

from __future__ import annotations

import tempfile
import urllib.robotparser
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tests.fakes.transport import FakeClock, FakeTransport, response
from tracehound.collect.autoprofile import REFUSE_AI, REFUSE_NO_LISTING, REFUSE_ROBOTS, build_profile
from tracehound.collect.fetch import Fetcher, user_agent
from tracehound.config import CollectSettings

BASE = "https://site.test"
PATHS = ("/", "/news/", "/feed.rss", "/news/feed.xml", "/sitemap.xml", "/news/sitemap.xml", "/news-sitemap.xml",
         "/sitemap_news.xml", "/private/")
SITEMAPS = ("/sitemap.xml", "/news/sitemap.xml", "/private/sitemap.xml", "/maps/index.xml")
FEEDS = ("/feed.rss", "/news/feed.xml", "/private/atom.xml", "https://other.test/x.rss")
RESERVING = "# Use of this content to train artificial intelligence models is not permitted."
HARMLESS = "# Welcome, crawlers. Please keep to the rules below."
XML = b"<?xml version='1.0'?><urlset/>"

rules = st.lists(st.tuples(st.sampled_from(("Allow", "Disallow")), st.sampled_from(PATHS)), max_size=4)


@st.composite
def sites(draw) -> dict:
    """A robots.txt with random groups for * and tracehound, Sitemap lines and an optional comment; a homepage
    with or without feed links and names; optional ai.txt and tdmrep.json; news sitemap paths that may answer."""
    lines = []
    comment = draw(st.sampled_from((None, RESERVING, HARMLESS)))
    if comment:
        lines.append(comment)
    for agent in draw(st.lists(st.sampled_from(("*", "tracehound")), unique=True, max_size=2)):
        lines.append(f"User-agent: {agent}")
        lines += [f"{verb}: {path}" for verb, path in draw(rules)]
        lines.append("")
    lines += [f"Sitemap: {BASE}{p}" for p in draw(st.lists(st.sampled_from(SITEMAPS), unique=True, max_size=3))]
    feeds = draw(st.lists(st.sampled_from(FEEDS), unique=True, max_size=3))
    head = "".join(f'<link rel="alternate" type="application/rss+xml" href="{f}">' for f in feeds)
    if draw(st.booleans()):
        head += '<meta property="og:site_name" content="Site Daily">'
    if draw(st.booleans()):
        head += "<title>Home | Site Daily</title>"
    return {"robots": "\n".join(lines) + "\n", "home": f"<html><head>{head}</head><body>x</body></html>",
            "ai": draw(st.sampled_from((None, "User-agent: *\nDisallow: /\n", "User-agent: *\nAllow: /\n"))),
            "tdm": draw(st.sampled_from((None, 0, 1))),
            "news_xml": draw(st.lists(st.sampled_from(("/news-sitemap.xml", "/sitemap_news.xml")), unique=True))}


def replies(site: dict) -> dict:
    out = {f"{BASE}/robots.txt": [response(200, site["robots"].encode(), {"Content-Type": "text/plain"})],
           f"{BASE}/": [response(200, site["home"].encode(), url=f"{BASE}/")],
           f"{BASE}/ai.txt": [response(404, b"") if site["ai"] is None
                              else response(200, site["ai"].encode(), {"Content-Type": "text/plain"})],
           f"{BASE}/.well-known/tdmrep.json": [
               response(404, b"") if site["tdm"] is None else
               response(200, f'[{{"location": "/", "tdm-reservation": {site["tdm"]}}}]'.encode(),
                        {"Content-Type": "application/json"})]}
    for path in ("/news-sitemap.xml", "/sitemap_news.xml"):
        out[BASE + path] = [response(200, XML, {"Content-Type": "application/xml"}) if path in site["news_xml"]
                            else response(404, b"")]
    return out


@settings(deadline=None)
@given(sites())
def test_automatic_profiles_respect_access_rules(site):
    """A profile only when robots.txt allows / for tracehound and nothing reserves AI use; every recorded listing
    is allowed by robots.txt; refusals carry a defined reason (Requirements 11.4, 11.5)."""
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(site["robots"].splitlines())
    agent = user_agent()
    root_allowed = parser.can_fetch(agent, f"{BASE}/")
    reserved = site["robots"].startswith(RESERVING) or site["ai"] == "User-agent: *\nDisallow: /\n" \
        or site["tdm"] == 1
    clock = FakeClock()
    with tempfile.TemporaryDirectory() as cache:
        fetcher = Fetcher(CollectSettings(), Path(cache), 1, clock=clock,
                          transport=FakeTransport(clock, replies(site)))
        result = build_profile("site.test", fetcher)

    if not root_allowed:
        assert result.reason == REFUSE_ROBOTS
    elif reserved:
        assert result.reason == REFUSE_AI
    if result.accepted:
        assert root_allowed and not reserved and result.reason is None
        listings = [u for urls in result.profile["discovery"].values() for u in urls]
        assert listings
        for url in listings:
            assert parser.can_fetch(agent, url), url
    else:
        assert result.reason in (REFUSE_ROBOTS, REFUSE_AI, REFUSE_NO_LISTING)
        if root_allowed and not reserved:
            assert result.reason == REFUSE_NO_LISTING
