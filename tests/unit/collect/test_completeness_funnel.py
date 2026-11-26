"""The completeness funnel over a real collect run of synthetic news sources (Requirements 11.2, 11.4, 11.8)."""

from __future__ import annotations

import datetime

import pytest

from tests.fakes.transport import FakeClock, response
from tests.fakes.wayback import SiteTransport, article, rss
from tracehound.adapters.news import NewsAdapter
from tracehound.adapters.news_seeds import NewsSeedReader
from tracehound.collect.completeness import COUNT_FIELDS, load_records
from tracehound.collect.fetch import Fetcher, user_agent
from tracehound.collect.run import collect
from tracehound.collect.wayback import reset_budgets
from tracehound.config import CollectSettings, RunConfig, SourcesSettings, Subject, Window
from tracehound.graph.interface import open_store
from tracehound.profiles import load_profiles
from tracehound.runs import graph_path

WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 7))
KEYS = ("alpha", "beta", "gamma")
PROFILE_TOML = """\
key = "{key}"
name = "{key}"
adapter = "news"
kind = "newspaper"
domains = ["{key}.test"]

[access]
status = "open"
min_interval_seconds = 1.0
paywall_markers = ["subscribe to keep reading"]

[discovery]
rss = ["https://{key}.test/feed.rss", "https://{key}.test/old.rss"]
"""


def u(key: str, path: str) -> str:
    return f"https://{key}.test/news/{path}"


SEED = u("beta", "seed")
REFERENCE = "https://ref.test/page"
STORY = "Harbour Board approves the dredging plan"


def site_replies() -> dict:
    """URL -> reply for every page of the three sources."""
    old = "Mon, 10 Feb 2025 10:00:00 +0000"
    alpha = [u("alpha", n) for n in ("ok", "paywall", "gone", "big", "weather")]
    beta = [u("beta", n) for n in ("ok", "copy")]
    gamma = [u("gamma", n) for n in ("ok", "gone")]
    replies = {
        "https://alpha.test/feed.rss": response(200, rss(alpha)),
        "https://alpha.test/old.rss": response(200, rss([u("alpha", "old")], date=old)),
        "https://beta.test/feed.rss": response(200, rss(beta)),
        "https://beta.test/old.rss": response(404, b""),
        "https://gamma.test/feed.rss": response(404, b""),
        "https://gamma.test/old.rss": response(404, b""),
        u("alpha", "ok"): response(200, article(STORY, "2025-03-02")),
        u("alpha", "paywall"): response(200, article("Harbour Board vote", "2025-03-03",
                                                     extra="subscribe to keep reading")),
        u("alpha", "gone"): response(404, b""),
        u("alpha", "big"): response(200, b"x", truncated=True),
        u("alpha", "weather"): response(200, article("Weather turns cold", "2025-03-03").replace(
            b"Harbour Board", b"")),
        u("alpha", "up"): response(200, article("Harbour Board earlier story", "2025-03-01")),
        u("beta", "ok"): response(200, article("Harbour Board meets", "2025-03-04")),
        u("beta", "copy"): response(200, article(STORY, "2025-03-03")),
        SEED: response(200, article("Harbour Board seed story", "2025-03-05", [u("alpha", "up"), REFERENCE])),
        REFERENCE: response(200, article("Reference page", "2025-02-20")),
        u("gamma", "ok"): response(200, article("Harbour Board in gamma", "2025-03-04")),
        u("gamma", "gone"): response(503, b""),
    }
    archived = {"https://gamma.test/feed.rss": rss([u("gamma", "ok"), u("gamma", "gone")]),
                u("gamma", "gone"): article("Harbour Board archived story", "2025-03-04")}
    return replies, archived


@pytest.fixture(autouse=True)
def _fresh_budgets():
    reset_budgets()
    yield
    reset_budgets()


@pytest.mark.parametrize("fallback", [False, True])
def test_completeness_funnel_holds_for_every_source(tmp_path, fallback):
    """Every profile's record passes its funnel check, read_archived <= read_full + read_partial, archived
    documents appear only with the fallback on, and the Source node counts equal the records
    (Requirements 11.2, 11.4, 11.8)."""
    sources = tmp_path / "sources"
    sources.mkdir()
    for key in KEYS:
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    profiles = load_profiles(sources)
    settings = CollectSettings(archive_fallback=fallback, max_retries=0)
    config = RunConfig(name="demo", adapter="news", topic="t", subject=Subject("Harbour Board"), window=WINDOW,
                       sources=SourcesSettings(KEYS, sources), collect=settings)
    run_dir = tmp_path / "demo"
    run_dir.mkdir()
    store = open_store(graph_path(run_dir))
    store.ensure_schema()
    store.run("upsert_run", {"id": "demo-g0001", "props": {"name": "demo", "generation": 1}})

    replies, archived = site_replies()
    clock = FakeClock()
    transport = SiteTransport(clock, archived=archived)
    transport.replies = {url: [reply] for url, reply in replies.items()}
    fetcher = Fetcher(settings, run_dir / "cache", user_agent(), 1, clock=clock, transport=transport)
    adapter = NewsAdapter()
    try:
        change = collect(config, adapter, store, run_dir, fetcher, profiles=profiles,
                         seed_reader=NewsSeedReader((SEED,), adapter), seed_urls=[SEED])
        nodes = store.read("graph_nodes")
    finally:
        store.close()

    records = load_records(run_dir / "collect")[1]
    assert set(records) == set(KEYS)
    stored = {n["key"]: dict(n["properties"]) for n in nodes if n["label"] == "Source"}
    for key in KEYS:
        rec = records[key]
        rec.check()
        assert rec.read_archived <= rec.read_full + rec.read_partial
        assert rec == change.completeness[key]
        for name in COUNT_FIELDS:
            assert stored[key]["unreadable" if name == "unreadable_total" else name] == getattr(rec, name), name

    alpha, beta, gamma = records["alpha"], records["beta"], records["gamma"]
    assert alpha.unreadable == {"http_error": 1, "paywall": 1, "too_large": 1}
    assert (alpha.skipped_window, alpha.not_relevant, alpha.copies + beta.copies) == (1, 1, 1)
    assert alpha.found_by.get("upstream") == 1 and beta.found_by.get("seed") == 1
    assert stored["site_ref_test"]["in_corpus"] is False
    if fallback:
        assert gamma.read_archived == 1 and gamma.read_full + gamma.read_partial == 2
    else:
        assert sum(r.read_archived for r in records.values()) == 0
        assert gamma.listed == 0
