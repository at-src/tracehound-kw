"""News seed URLs and the upstream walk (Requirements 46.1-46.7, 10.6, 8.4)."""

from __future__ import annotations

import collections
import dataclasses
import datetime
import json

import pytest

from tests.fakes.transport import FakeClock, FakeTransport, response
from tracehound.adapters.news import NewsAdapter
from tracehound.adapters.news_seeds import read_seeds
from tracehound.cli import main
from tracehound.collect import fetch as fetch_module
from tracehound.collect.fetch import Fetcher, user_agent
from tracehound.config import CollectSettings, PrimarySettings, SeedSettings, Window, load_run_config, write_run_config
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.profiles import AccessNotes, SourceProfile
from tracehound.runs import graph_path

WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 31))
PROFILE = SourceProfile(key="daily", name="Daily", adapter="news", kind="newspaper", region=None,
                        domains=("daily.test",), aliases=(), access=AccessNotes("open", min_interval_seconds=0.0))
PRIMARY = PrimarySettings(domains=("gov.test",))
SEED = "https://daily.test/news/seed"
UP1, UP2, UP3 = "https://daily.test/news/up1", "https://daily.test/news/up2", "https://daily.test/news/up3"
GOV, BLOG, BLOCKED = "https://gov.test/filing", "https://blog.test/post", "https://blocked.test/x"
FILLER = " ".join(f"Sentence {i} tells about the bridge works and the river crossing today." for i in range(6))


def page(title: str, date: str, links=()) -> bytes:
    anchors = " ".join(f'<a href="{u}">source {i}</a>' for i, u in enumerate(links))
    return (f"<html><head><title>{title}</title>"
            f"<meta property=\"article:published_time\" content=\"{date}T10:00:00+00:00\"></head>"
            f"<body><article><h1>{title}</h1><p>{FILLER} See {anchors}.</p><p>{FILLER}</p></article>"
            "</body></html>").encode()


def site() -> dict:
    return {
        SEED: page("Weather report", "2024-12-01", [UP1, GOV, BLOG, BLOCKED]),
        UP1: page("Earlier story", "2025-03-02", [UP2, SEED]),
        UP2: page("Earliest story", "2025-03-01", [UP3]),
        UP3: page("Too deep", "2025-02-01"),
        GOV: page("Filing", "2025-02-27"),
        BLOG: page("Blog post", "2025-02-28"),
        "https://blocked.test/robots.txt": response(200, b"User-agent: *\nDisallow: /\n"),
        "https://daily.test/news/gone": response(404, b"gone"),
    }


def walk(tmp_path, urls=(SEED,), **seed_settings):
    clock = FakeClock()
    replies = {u: [r if not isinstance(r, bytes) else response(200, r, url=u)] for u, r in site().items()}
    transport = FakeTransport(clock, replies)
    fetcher = Fetcher(CollectSettings(), tmp_path / "cache", user_agent(), 1, clock=clock, transport=transport)
    settings = SeedSettings(urls=tuple(urls), **seed_settings)
    docs, outcomes, capped = read_seeds(settings, {"daily": PROFILE}, PRIMARY, WINDOW, fetcher, NewsAdapter())
    pages = [u for u in transport.urls() if not u.endswith("/robots.txt")]
    return docs, outcomes, capped, pages


def test_walk_keeps_seed_and_classifies_upstream_pages(tmp_path):
    """The seed is kept although off-subject and outside the window; upstream pages are a profile's counted
    documents, primary documents or reference documents; robots-disallowed pages are missing and never
    requested; nothing is fetched twice and depth stops at follow_depth (Requirements 46.1-46.6, 10.6)."""
    docs, outcomes, capped, pages = walk(tmp_path)
    by_url = {d.canonical_url: d for d in docs}
    assert set(by_url) == {SEED, UP1, UP2, GOV, BLOG} and not capped
    assert (by_url[SEED].found_by, by_url[SEED].profile) == ("seed", "daily")
    assert (by_url[UP1].found_by, by_url[UP1].source) == ("upstream", "daily")
    assert by_url[GOV].type == "primary" and by_url[GOV].source == "site_gov_test"
    assert (by_url[BLOG].source, by_url[BLOG].profile, by_url[BLOG].type) == ("site_blog_test", "seeds", "story")
    [outcome] = outcomes
    assert (outcome.outcome, outcome.outside_window, outcome.upstream_read) == ("kept", True, 4)
    assert outcome.missing_pages == [{"url": BLOCKED, "depth": 1, "reason": "robots"}]
    assert BLOCKED not in pages and UP3 not in pages
    assert max(collections.Counter(pages).values()) == 1


def test_seed_order_and_repeats_do_not_matter(tmp_path):
    """Seeds are canonicalised, merged and sorted (Requirement 46.1)."""
    first = walk(tmp_path / "a", [SEED, BLOG])
    second = walk(tmp_path / "b", [BLOG, SEED + "?utm_source=x", SEED])
    assert [d.id for d in first[0]] == [d.id for d in second[0]]
    assert [o.canonical_url for o in first[1]] == [o.canonical_url for o in second[1]] == [BLOG, SEED]


@pytest.mark.parametrize("settings, read, upstream_missing, skipped, capped", [
    ({"follow_depth": 0}, [SEED], 0, 0, False),
    ({"max_links_per_document": 1}, [SEED], 1, 0, False),          # only the first sorted link: BLOCKED
    ({"follow_depth": 1}, [SEED, BLOG, UP1, GOV], 1, 0, False),
    ({"max_upstream_pages": 1}, [SEED, BLOG], 1, 2, True),
])
def test_depth_link_and_upstream_caps(tmp_path, settings, read, upstream_missing, skipped, capped):
    """follow_depth, max_links_per_document and max_upstream_pages bound the walk; pages over the upstream
    cap are counted as skipped and not requested (Requirements 46.3, 46.4, 8.4)."""
    docs, [outcome], was_capped, pages = walk(tmp_path, **settings)
    assert [d.canonical_url for d in docs] == read and pages == read
    assert (outcome.upstream_missing, outcome.upstream_skipped_cap, was_capped) == (upstream_missing, skipped,
                                                                                    capped)


def test_unreadable_and_outside_seeds(tmp_path):
    """A disallowed or unreadable seed gives no document and is recorded as missing; a seed outside every
    profile gets a run-local site source (Requirements 46.2, 46.5, 46.7)."""
    docs, outcomes, _, pages = walk(tmp_path, [BLOCKED, "https://daily.test/news/gone", BLOG], follow_depth=0)
    assert [d.canonical_url for d in docs] == [BLOG]
    by_url = {o.canonical_url: o for o in outcomes}
    assert by_url[BLOCKED].outcome == "missing:robots" and BLOCKED not in pages
    assert by_url["https://daily.test/news/gone"].outcome.startswith("missing:")
    assert by_url["https://daily.test/news/gone"].document_id is None
    assert (by_url[BLOG].source, by_url[BLOG].profile, docs[0].source) == ("site_blog_test", "seeds",
                                                                           "site_blog_test")


PROFILE_TOML = """\
key = "daily"
name = "Daily"
adapter = "news"
kind = "newspaper"
domains = ["daily.test"]

[access]
status = "open"

[discovery]
rss = ["https://daily.test/feed.rss"]
"""


def set_config(run_dir, **changes):
    config = load_run_config(run_dir / "run.toml")
    write_run_config(dataclasses.replace(config, **changes), run_dir / "run.toml")


@pytest.fixture
def news_cli(tmp_path, monkeypatch, capsys):
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "daily.toml").write_text(PROFILE_TOML, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    clock = FakeClock()
    replies = {u: [r if not isinstance(r, bytes) else response(200, r, url=u)] for u, r in site().items()}
    transport = FakeTransport(clock, replies)
    monkeypatch.setattr(fetch_module, "UrllibTransport", lambda *a, **k: transport)
    monkeypatch.setattr(fetch_module, "SystemClock", lambda *a, **k: clock)
    runs = tmp_path / "runs"

    def cli(*argv):
        code = main(["--json", "--runs-dir", str(runs), *argv])
        return code, json.loads(capsys.readouterr().out)

    code, envelope = cli("init", "demo", "--adapter", "news", "--topic", "t", "--subject", "Harbour Board",
                         "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "daily")
    assert code == ExitCode.OK, envelope["errors"]
    set_config(runs / "demo", primary=PRIMARY)
    return cli, runs / "demo", transport


def test_collect_seed_end_to_end(news_cli):
    """`collect --seed` reads the seed and its upstream pages into the graph: profile documents counted,
    the primary page uncounted, the reference page with status reference and no text, the run-level seed
    record and collect/seeds.json written (Requirements 46.1-46.7, 10.6)."""
    cli, run_dir, transport = news_cli
    code, envelope = cli("collect", "demo", "--seed", SEED)
    assert code == ExitCode.OK, envelope["errors"]
    seeds = json.loads((run_dir / "collect" / "seeds.json").read_text(encoding="utf-8"))["1"]
    [seed] = seeds["seeds"]
    assert (seed["outcome"], seed["upstream_read"], seed["upstream_missing"]) == ("kept", 4, 1)
    store = open_store(graph_path(run_dir))
    try:
        nodes = store.read("graph_nodes")
        run = store.read("run_info")[0]
    finally:
        store.close()
    props = [dict(n["properties"]) for n in nodes if n["label"] == "Document"]
    docs = {p["canonical_url"]: p for p in props}
    assert docs[SEED]["counted"] is True and docs[SEED]["found_by"] == "seed"
    assert docs[UP1]["found_by"] == "upstream" and docs[UP1]["counted"] is True
    assert (docs[GOV]["type"], docs[GOV]["counted"]) == ("primary", False)
    assert (docs[BLOG]["status"], docs[BLOG]["counted"], docs[BLOG].get("summary")) == ("reference", False, None)
    assert BLOCKED not in docs
    assert envelope["result"]["sources"]["daily"]["read_full"] + envelope["result"]["sources"]["daily"][
        "read_partial"] == 3
    assert (run["seed_urls"], run["seed_read"], run["seed_unreadable"]) == ([SEED], 2, 1)
    assert BLOCKED not in transport.urls()


def source_props(run_dir):
    store = open_store(graph_path(run_dir))
    try:
        nodes = store.read("graph_nodes")
    finally:
        store.close()
    return {n["key"]: dict(n["properties"]) for n in nodes if n["label"] == "Source"}


@pytest.mark.parametrize("extra_seeds, in_corpus", [((), False), (("https://blog.test/other",), True)])
def test_reference_only_site_source_is_outside_the_corpus(news_cli, extra_seeds, in_corpus):
    """A site source holding only reference documents is not in the corpus; one that also holds a read
    seed is (Requirements 46.5, 46.7)."""
    cli, run_dir, transport = news_cli
    transport.replies["https://blog.test/other"] = [response(200, page("Other post", "2025-03-03"),
                                                             url="https://blog.test/other")]
    argv = [a for u in (SEED, *extra_seeds) for a in ("--seed", u)]
    code, envelope = cli("collect", "demo", *argv)
    assert code == ExitCode.OK, envelope["errors"]
    sources = source_props(run_dir)
    assert sources["site_blog_test"]["in_corpus"] is in_corpus
    assert sources["daily"]["in_corpus"] is True


def test_collect_seed_cap_is_partial_and_bad_seed_is_usage(news_cli):
    """The upstream cap makes collect exit PARTIAL; an invalid --seed is USAGE before any request
    (Requirements 46.4, 8.4)."""
    cli, run_dir, transport = news_cli
    set_config(run_dir, seeds=SeedSettings(max_upstream_pages=1))
    before = len(transport.requests)
    code, _ = cli("collect", "demo", "--seed", "ftp://daily.test/x")
    assert code == ExitCode.USAGE and len(transport.requests) == before
    code, envelope = cli("collect", "demo", "--seed", SEED)
    assert code == ExitCode.PARTIAL, envelope["errors"]
    assert envelope["result"]["partial"] is True


def test_news_adapter_offers_its_seed_reader():
    """The news adapter's ``seed_reader(urls)`` is the hook ``collect`` uses (Requirement 46.1)."""
    from tracehound.adapters.news_seeds import NewsSeedReader  # noqa: PLC0415

    reader = NewsAdapter().seed_reader(["https://daily.test/a"])
    assert isinstance(reader, NewsSeedReader) and reader.urls == ("https://daily.test/a",)
