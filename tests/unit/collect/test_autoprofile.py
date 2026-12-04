"""Automatic news source profiles (Requirements 11.3, 11.4, 11.5)."""

from __future__ import annotations

import dataclasses
import datetime

import pytest

from tests.fakes.transport import FakeClock, FakeTransport, response
from tests.fakes.wayback import article, rss
from tracehound.adapters.news import NewsAdapter
from tracehound.collect.autoprofile import build_profile, is_primary_domain, linked_domains, profile_toml, \
    reserves_ai_use, site_name
from tracehound.collect.fetch import Fetcher
from tracehound.collect.run import collect
from tracehound.config import CollectSettings, RunConfig, SourcesSettings, Subject, Window
from tracehound.graph.interface import open_store
from tracehound.profiles import check_profiles, load_profiles, load_run_profiles
from tracehound.runs import graph_path

XML = {"Content-Type": "application/xml"}
HOME = (b'<html><head><title>Home | Example Daily</title>'
        b'<link rel="alternate" type="application/rss+xml" href="/feed.rss">'
        b'<link rel="alternate" type="application/atom+xml" href="https://elsewhere.test/atom.xml">'
        b"</head><body>front page</body></html>")


def fetcher_for(tmp_path, replies):
    clock = FakeClock()
    transport = FakeTransport(clock, {u: [r] for u, r in replies.items()})
    return Fetcher(CollectSettings(), tmp_path / "cache", 1, clock=clock, transport=transport), transport


def test_profile_from_robots_sitemaps_and_homepage_feed_passes_the_profile_check(tmp_path):
    """Sitemap lines and same-site homepage feeds are recorded; a robots-disallowed news sitemap path is not
    requested or recorded; the profile passes the shared and news checks (Requirements 11.3, 11.4)."""
    robots = (b"User-agent: *\nDisallow: /news-sitemap.xml\n"
              b"Sitemap: https://exampledaily.test/sitemap.xml\nSitemap: https://exampledaily.test/news/sitemap.xml\n")
    fetcher, transport = fetcher_for(tmp_path, {
        "https://exampledaily.test/robots.txt": response(200, robots, {"Content-Type": "text/plain"}),
        "https://exampledaily.test/": response(200, HOME, url="https://exampledaily.test/"),
        "https://exampledaily.test/sitemap_news.xml": response(200, b"<?xml version='1.0'?><urlset/>", XML),
    })
    result = build_profile("www.exampledaily.test", fetcher)
    assert result.accepted and result.key == "exampledaily_test"
    profile = result.profile
    assert profile["name"] == "Example Daily" and profile["domains"] == ["exampledaily.test", "www.exampledaily.test"]
    assert profile["kind"] == "newspaper" and "region" not in profile
    assert profile["discovery"] == {
        "news_sitemap": ["https://exampledaily.test/news/sitemap.xml", "https://exampledaily.test/sitemap_news.xml"],
        "sitemap_index": ["https://exampledaily.test/sitemap.xml"],
        "rss": ["https://exampledaily.test/feed.rss"]}
    assert "https://exampledaily.test/news-sitemap.xml" not in transport.urls()
    assert "min_interval_seconds" not in profile["access"]

    folder = tmp_path / "sources"
    folder.mkdir()
    (folder / f"{result.key}.toml").write_text(profile_toml(profile), encoding="utf-8")
    check = check_profiles(folder)[result.key]
    assert check.ok, check.problems


@pytest.mark.parametrize(("replies", "reason"), [
    ({"https://site.test/robots.txt": response(200, b"User-agent: *\nDisallow: /\n")}, "robots"),
    ({"https://site.test/robots.txt": response(200, b"# Use of this content for training artificial\n"
                                                    b"# intelligence models is not permitted.\nUser-agent: *\n"
                                                    b"Sitemap: https://site.test/sitemap.xml\n")}, "ai_reservation"),
    ({"https://site.test/.well-known/tdmrep.json": response(
        200, b'[{"location": "/", "tdm-reservation": 1}]', {"Content-Type": "application/json"}),
      "https://site.test/robots.txt": response(200, b"Sitemap: https://site.test/sitemap.xml\n")}, "ai_reservation"),
    ({"https://site.test/ai.txt": response(200, b"User-agent: *\nDisallow: /\n", {"Content-Type": "text/plain"}),
      "https://site.test/robots.txt": response(200, b"Sitemap: https://site.test/sitemap.xml\n")}, "ai_reservation"),
    ({}, "no_listing"),
])
def test_refusals(tmp_path, replies, reason):
    """Disallow-all, an AI reservation (robots comment, ai.txt, tdmrep.json) and no listing refuse
    (Requirement 11.3)."""
    fetcher, _ = fetcher_for(tmp_path, replies)
    result = build_profile("site.test", fetcher)
    assert not result.accepted and result.reason == reason and result.key == "site_test"


def test_ai_comment_rule_and_title_names():
    """The comment rule needs an AI word and a reservation word in one comment block; titles are cut at
    separators (Requirement 11.3)."""
    assert reserves_ai_use("# LLM training is prohibited\nUser-agent: *") is not None
    assert reserves_ai_use("# Welcome crawlers\n# Disallow /private for everyone\nUser-agent: *") is None
    assert reserves_ai_use("# We use AI to write summaries\nUser-agent: *") is None
    assert site_name("Example Daily - Latest news", "exampledaily.test") == "Example Daily"
    assert site_name("Home | The Paper", "other.test") == "The Paper"


def test_linked_domains_skips_profiles_denylist_and_own_cdn():
    """Linked outlets are ordered by linking documents then name; social, video and CDN hosts and profile
    domains are left out (Requirement 11.4)."""
    docs = [("https://alpha.test/a", ["https://beta.test/1", "https://www.youtube.com/watch?v=1",
                                      "https://cdn.alpha.test/x.js", "https://gamma.test/1", "https://beta.test/2"]),
            ("https://alpha.test/b", ["https://www.beta.test/3", "https://known.test/x", "https://t.co/y"])]
    assert linked_domains(docs, ["alpha.test", "known.test"]) == [("beta.test", 2), ("gamma.test", 1)]


PROFILE = """\
key = "alpha"
name = "Alpha"
adapter = "news"
kind = "newspaper"
domains = ["alpha.test"]

[access]
status = "open"

[discovery]
rss = ["https://alpha.test/feed.rss"]
"""
WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 7))


def run_collect(tmp_path, max_auto_profiles=20, extra_links=(), cite_after=False):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "alpha.toml").write_text(PROFILE, encoding="utf-8")
    profiles = load_profiles(sources)
    settings = CollectSettings(max_retries=0, max_auto_profiles=max_auto_profiles)
    config = RunConfig(name="demo", adapter="news", topic="t", subject=Subject("Harbour Board"), window=WINDOW,
                       sources=SourcesSettings(("alpha",), sources), collect=settings)
    run_dir = tmp_path / "demo"
    run_dir.mkdir()
    store = open_store(graph_path(run_dir))
    store.ensure_schema()
    store.run("upsert_run", {"id": "demo-g0001", "props": {"name": "demo", "generation": 1}})
    links = ["https://other.test/news/b", "https://refuser.test/x", "https://www.youtube.com/watch?v=1",
             *extra_links]
    fetcher, transport = fetcher_for(run_dir, {
        "https://alpha.test/feed.rss": response(200, rss(["https://alpha.test/news/a"])),
        "https://alpha.test/news/a": response(200, article("Harbour Board story", "2025-03-02", links)),
        "https://other.test/": response(200, HOME.replace(b"Example Daily", b"Other News")),
        "https://other.test/feed.rss": response(200, rss(["https://other.test/news/b"])),
        "https://other.test/news/b": response(200, article("Harbour Board in other", "2025-03-03")),
        "https://refuser.test/robots.txt": response(200, b"User-agent: *\nDisallow: /\n"),
    })
    try:
        change = collect(config, NewsAdapter(), store, run_dir, fetcher, profiles=profiles)
        if cite_after:
            from tracehound.analyse.cite_stage import cite  # noqa: PLC0415
            cite(config, NewsAdapter(), store, run_dir, load_run_profiles(sources, run_dir), 1)
        nodes = store.read("graph_nodes")
        rels = store.read("graph_relationships")
    finally:
        store.close()
    if cite_after:
        return change, nodes, rels, transport
    return change, {n["key"]: dict(n["properties"]) for n in nodes if n["label"] == "Source"}, run_dir, sources


def test_collect_builds_linked_outlet_profiles_and_records_refusals(tmp_path):
    """A linked outlet gets a profile in <run>/sources/ and is read in the same generation; a refused one is a
    source in the completeness record with its reason; later stages load the profile (Requirement 11.4)."""
    change, sources, run_dir, folder = run_collect(tmp_path)
    assert change.auto_profiles == ("other_test",)
    assert dict(change.refused_profiles) == {"refuser_test": "robots"}
    assert (run_dir / "sources" / "other_test.toml").is_file()
    assert change.completeness["other_test"].read_full == 1
    refused = change.completeness["refuser_test"]
    assert refused.listed == 0 and refused.access_status == "blocked" and "robots" in refused.access_note
    assert sources["refuser_test"]["access_status"] == "blocked" and sources["other_test"]["read_full"] == 1
    assert "youtube_com" not in change.completeness
    assert "other_test" in load_run_profiles(folder, run_dir)


def test_max_auto_profiles_zero_builds_none(tmp_path):
    """collect.max_auto_profiles = 0 builds no profile and records no refusal (Requirement 11.4)."""
    change, _, run_dir, _ = run_collect(tmp_path, max_auto_profiles=0)
    assert change.auto_profiles == () and not change.refused_profiles
    assert set(change.completeness) == {"alpha"} and not (run_dir / "sources").exists()


def test_seed_outlet_without_a_profile_gets_one(tmp_path):
    """A seed on a domain no profile covers gets an automatic profile before discovery (Requirement 11.5)."""
    from tracehound.adapters.news_seeds import NewsSeedReader  # noqa: PLC0415

    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "alpha.toml").write_text(PROFILE, encoding="utf-8")
    config = RunConfig(name="demo", adapter="news", topic="t", subject=Subject("Harbour Board"), window=WINDOW,
                       sources=SourcesSettings(("alpha",), sources), collect=CollectSettings(max_retries=0))
    run_dir = tmp_path / "demo"
    run_dir.mkdir()
    store = open_store(graph_path(run_dir))
    store.ensure_schema()
    store.run("upsert_run", {"id": "demo-g0001", "props": {"name": "demo", "generation": 1}})
    seed = "https://seedpaper.test/news/s"
    fetcher, _ = fetcher_for(run_dir, {
        "https://alpha.test/feed.rss": response(200, rss([])),
        "https://seedpaper.test/": response(200, HOME),
        "https://seedpaper.test/feed.rss": response(200, rss([])),
        seed: response(200, article("Harbour Board seed", "2025-03-04")),
    })
    adapter = NewsAdapter()
    try:
        change = collect(dataclasses.replace(config), adapter, store, run_dir, fetcher,
                         profiles=load_profiles(sources), seed_reader=NewsSeedReader((seed,), adapter),
                         seed_urls=[seed])
    finally:
        store.close()
    assert change.auto_profiles == ("seedpaper_test",)
    assert change.completeness["seedpaper_test"].found_by.get("seed") == 1


@pytest.mark.parametrize(("domain", "expected"), [
    ("irs.gov", True), ("www.whitehouse.gov", True), ("home.treasury.gov", True), ("army.mil", True),
    ("www.gov.uk", True), ("hmrc.gov.uk", True), ("health.gov.au", True), ("IRS.GOV.", True),
    ("ir.spacex.com", True), ("investor.example.com", True), ("investors.example.co.uk", True),
    ("press.office.test", True), ("news.press.office.test", True),
    ("gov.example.com", False), ("governing.com", False), ("investopedia.com", False), ("ir.com", False),
    ("example.gov.company", False), ("myir.example.com", False), ("office.test", False), ("gov", False),
])
def test_is_primary_domain(domain, expected):
    """Government, military and investor-relations domains and [primary] domains are primary sources
    (Requirement 11.3)."""
    assert is_primary_domain(domain, ["press.office.test"]) is expected


def test_linked_primary_domains_get_no_profile_and_cite_as_primary(tmp_path):
    """Links to irs.gov and ir.example.com build no automatic profile, request nothing from those hosts, add no
    completeness record, and the cite stage writes CITES to uncounted primary documents (Requirement 11.3)."""
    change, nodes, rels, transport = run_collect(
        tmp_path, extra_links=["https://www.irs.gov/newsroom/notice", "https://ir.example.com/news/results"],
        cite_after=True)
    assert change.auto_profiles == ("other_test",)
    assert change.primary_domains == ("ir.example.com", "irs.gov")
    assert dict(change.refused_profiles) == {"refuser_test": "robots"}
    assert not {"irs_gov", "ir_example_com"} & set(change.completeness)
    assert not [u for u in transport.urls() if "irs.gov" in u or "ir.example.com" in u]
    docs = {n["key"]: dict(n["properties"]) for n in nodes if n["label"] == "Document"}
    primary = {k: p for k, p in docs.items() if p.get("type") == "primary"}
    assert {p["canonical_url"].split("/")[2].removeprefix("www.") for p in primary.values()} == {"irs.gov",
                                                                                               "ir.example.com"}
    assert all(p["counted"] is False for p in primary.values())
    cited = {r["to_key"] for r in rels if r["type"] == "CITES"}
    assert set(primary) <= cited


def test_seed_on_a_primary_domain_gets_no_profile(tmp_path):
    """A seed outlet on a primary domain is not given an automatic profile (Requirement 11.3)."""
    from tracehound.collect.run import _AutoProfiles  # noqa: PLC0415

    fetcher, transport = fetcher_for(tmp_path, {})
    auto = _AutoProfiles({}, tmp_path, fetcher, 5)
    assert auto.build([("", ["https://www.irs.gov/newsroom/s", "https://ir.example.com/s"])]) == []
    assert auto.primary == ["ir.example.com", "irs.gov"] and not auto.refused and auto.left == 5
    assert transport.urls() == []
