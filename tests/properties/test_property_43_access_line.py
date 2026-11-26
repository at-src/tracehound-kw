"""Property 43: the access line holds in every mode (Requirements 48.5, 48.6)."""

from __future__ import annotations

import collections
import datetime
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from hypothesis import given, settings
from hypothesis import strategies as st

from tests.fakes.transport import FakeClock, response
from tests.fakes.wayback import WAYBACK_HOSTS, SiteTransport, article, rss, wayback_targets
from tracehound.adapters.base import Unreadable
from tracehound.adapters.news import NewsAdapter
from tracehound.adapters.news_seeds import read_seeds
from tracehound.collect.fetch import Fetcher, user_agent
from tracehound.collect.records import KnownDocuments
from tracehound.collect.wayback import reset_budgets
from tracehound.config import CollectSettings, PrimarySettings, RelevanceSettings, SeedSettings, Subject, Window
from tracehound.profiles import AccessNotes, SourceProfile

SITE = "https://src.test"
HOST = "src.test"
WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 7))
SUBJECT = Subject("Harbour Board")
PAGES = tuple(f"{SITE}/news/{i}" for i in range(6))
FEED = f"{SITE}/feed.rss"
MARKERS = {"paywall": "subscribe to keep reading", "login": "sign in to read", "bot_check": "are you a robot"}
BLOCKED_OUTCOMES = frozenset({"paywall", "login", "bot_check", "robots"})
ARCHIVE_INTERVAL = 5.0
ROBOTS = b"User-agent: *\nDisallow: /news/5\n"   # one page is always robots-disallowed
PROFILE_TOML = """\
[access]
status = "open"
paywall_markers = ["subscribe to keep reading"]
login_markers = ["sign in to read"]
bot_check_markers = ["are you a robot"]
"""

# How a page answers directly: an access control, a 403 carrying a marker, or a plain answer.
ANSWERS = st.sampled_from(["paywall", "login", "bot_check", "captcha", "403_paywall", "403_captcha", "ok", "404"])
# What a capture holds: a readable copy or a copy that itself shows an access control.
CAPTURES = st.sampled_from(["ok", "paywall", "captcha"])


def body(kind: str, title: str) -> bytes:
    if kind == "captcha":
        return article(title, "2025-03-03", extra='<div class="g-recaptcha"></div>')
    if kind in MARKERS:
        return article(title, "2025-03-03", extra=MARKERS[kind])
    return article(title, "2025-03-03")


def direct(kind: str, title: str, url: str):  # noqa: ANN201
    if kind == "404":
        return response(404, b"gone", url=url)
    if kind.startswith("403_"):
        return response(403, body(kind[4:], title), url=url)
    return response(200, body(kind, title), url=url)


# tracehound-v1 Property 43: The access line holds in every mode
@settings(max_examples=100, deadline=None)
@given(
    answers=st.fixed_dictionaries({u: ANSWERS for u in PAGES}),
    captures=st.fixed_dictionaries({u: CAPTURES for u in PAGES}),
    fallback=st.booleans(),
    interval=st.floats(1.0, 3.0),
    links=st.fixed_dictionaries({u: st.sets(st.sampled_from(PAGES), max_size=3) for u in PAGES}),
)
def test_property_43_access_line(answers, captures, fallback, interval, links):
    """Requirements 48.5, 48.6: every request carries the same user agent; a page behind a paywall, login or
    bot check is requested at most once per run and never looked up in the archive; no page whose direct
    outcome was an access control or robots is read from an archive, and no capture showing an access control
    is read; per-host spacing holds."""
    ua = user_agent()
    titles = {u: f"Harbour Board story {i}" for i, u in enumerate(PAGES)}

    def site(url: str):  # noqa: ANN202
        parts = urlsplit(url)
        if parts.hostname != HOST:
            return None
        if parts.path == "/robots.txt":
            return response(200, ROBOTS, {"Content-Type": "text/plain"}, url=url)
        if url == FEED:
            return response(200, rss(PAGES), url=url)
        page = f"{SITE}{parts.path}"
        if page in answers:
            reply = direct(answers[page], titles[page], url)
            if reply.status == 200 and answers[page] == "ok":
                return response(200, article(titles[page], "2025-03-03", sorted(links[page])), url=url)
            return reply
        return response(404, b"", url=url)

    reset_budgets()
    clock = FakeClock()
    archived = {u: body(captures[u], titles[u]) for u in PAGES}
    transport = SiteTransport(clock, site=site, archived=archived)
    collect_settings = CollectSettings(archive_fallback=fallback, max_retries=1,
                                       archive_min_interval_seconds=ARCHIVE_INTERVAL)
    adapter = NewsAdapter()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "src.toml"
        path.write_text(PROFILE_TOML, encoding="utf-8")
        profile = SourceProfile(key="src", name="Src", adapter="news", kind="newspaper", region=None,
                                domains=(HOST,), aliases=(), access=AccessNotes("open", min_interval_seconds=interval),
                                adapter_section={"discovery": {"rss": [FEED]}}, path=path)
        fetcher = Fetcher(collect_settings, Path(tmp) / "cache", ua, 1, clock=clock, transport=transport)
        found = adapter.discover(profile, WINDOW, SUBJECT, collect_settings,
                                 RelevanceSettings(listing_prefilter=False), {}, fetcher, KnownDocuments())
        reads = [adapter.read(c, profile, WINDOW, fetcher) for c in found.candidates]
        # The same pages again, as seeds: a second route to every page in the same run.
        docs, _, _ = read_seeds(SeedSettings(urls=PAGES), {"src": profile}, PrimarySettings(), WINDOW, fetcher,
                                adapter)
    reset_budgets()

    blocked = {u for u, a in answers.items() if a not in ("ok", "404")} | {f"{SITE}/news/5"}
    assert all(r.headers == {"User-Agent": ua} for r in transport.requests)
    counts = collections.Counter(r.url for r in transport.requests)
    targets = {t for r in transport.requests for t in wayback_targets(r.url)}
    for url in blocked:
        assert counts[url] <= 1, f"{url} requested {counts[url]} times"
        assert url not in targets, f"{url} looked up in the archive"

    read_docs = [r for r in reads if not isinstance(r, Unreadable)] + list(docs)
    for doc in read_docs:
        if doc.access == "archived":
            assert fallback and doc.url not in blocked
            assert captures[doc.url] == "ok"
        assert not any(m in doc.text for m in MARKERS.values()) and "g-recaptcha" not in doc.text
    for result in reads:
        if isinstance(result, Unreadable) and result.candidate.url in blocked:
            assert result.reason in BLOCKED_OUTCOMES

    last: dict[str, float] = {}
    for request in transport.requests:
        host = urlsplit(request.url).hostname
        if host in last:
            needed = ARCHIVE_INTERVAL if host in WAYBACK_HOSTS else interval
            assert request.time - last[host] >= needed - 1e-9, f"spacing broken on {host}"
        last[host] = request.time
