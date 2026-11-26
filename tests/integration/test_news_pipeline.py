"""The news adapter end to end: init, collect, cite, trace and rank over local HTTP (Requirements 4.14, 17.1,
18.1, 19.1).

Two synthetic outlets with distinct profile domains are served by one server
on 127.0.0.1: ``HTTP_PROXY`` points at it, so the fetcher's requests for the
outlets' hosts arrive there and are answered by host. Article B links to
article A through a www host on a secondary domain of A's profile and also
credits A's outlet by name. The fetcher's clock is a fake clock.
"""

from __future__ import annotations

import json
import math

import pytest

from tests.fakes.http_server import LocalServer
from tests.fakes.transport import FakeClock
from tests.fakes.wayback import article, news_sitemap
from tracehound.cli import main
from tracehound.collect import fetch as fetch_module
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path

pytestmark = pytest.mark.integration

A_HOST, A_SECONDARY, B_HOST = "harbourgazette.test", "gazette-news.test", "baycourier.test"
A_PATH, B_PATH = "/news/harbour-board-fees", "/news/harbour-board-reaction"
A_URL = f"http://{A_HOST}{A_PATH}"
A_LINKED = f"http://www.{A_SECONDARY}{A_PATH}"
B_URL = f"http://{B_HOST}{B_PATH}"


def profile_toml(key: str, name: str, domains: list[str]) -> str:
    host = domains[0]
    return f"""\
key = "{key}"
name = "{name}"
adapter = "news"
kind = "newspaper"
domains = {json.dumps(domains)}

[access]
status = "open"
min_interval_seconds = 1.0

[discovery]
news_sitemap = ["http://{host}/news-sitemap.xml"]
article_url_pattern = "/news/harbour-board-"
"""


def sites():  # noqa: ANN201
    html, xml = "text/html; charset=utf-8", "application/xml"
    pages = {
        (A_HOST, A_PATH): article("Harbour Board raises mooring fees", "2025-03-03"),
        (B_HOST, B_PATH): article("Harbour Board fee rise draws reaction", "2025-03-04", [A_LINKED],
                                  extra="The Harbour Board raised its fees, according to Harbour Gazette."),
        (A_HOST, "/news-sitemap.xml"): news_sitemap([A_URL]),
        (B_HOST, "/news-sitemap.xml"): news_sitemap([B_URL], date="2025-03-04"),
    }

    def route(host: str, path: str):  # noqa: ANN202
        if path == "/robots.txt":
            return 200, "text/plain", b"User-agent: *\nAllow: /\n"
        if (host, path) in pages:
            return 200, xml if path.endswith(".xml") else html, pages[(host, path)]
        return 404, "text/plain", b"not found"

    return route


@pytest.fixture
def proxy(monkeypatch):
    with LocalServer(sites(), by_host=True) as server:
        for name in ("NO_PROXY", "no_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("HTTP_PROXY", server.base)
        monkeypatch.setenv("http_proxy", server.base)
        clock = FakeClock()
        monkeypatch.setattr(fetch_module, "SystemClock", lambda: clock)
        yield server


def test_news_pipeline_end_to_end(tmp_path, monkeypatch, capsys, proxy):
    """B, which links to A on a secondary www domain and credits A's outlet by name, is downstream of A with
    direct reach 1, and the PageRank scores of the members sum to 1."""
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "gazette.toml").write_text(profile_toml("gazette", "Harbour Gazette", [A_HOST, A_SECONDARY]),
                                          encoding="utf-8")
    (sources / "courier.toml").write_text(profile_toml("courier", "Bay Courier", [B_HOST]), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"

    def cli(*argv):  # noqa: ANN002, ANN202
        code = main(["--json", "--runs-dir", str(runs), "--sources-dir", str(sources), *argv])
        envelope = json.loads(capsys.readouterr().out)
        assert code == ExitCode.OK, envelope["errors"]
        return envelope["result"]

    cli("init", "p", "--adapter", "news", "--topic", "t", "--subject", "Harbour Board",
        "--start", "2025-03-01", "--end", "2025-03-07", "--sources", "gazette,courier")
    cli("collect", "p")
    cli("cite", "p")

    store = open_store(graph_path(runs / "p"))
    try:
        docs = {dict(n["properties"])["canonical_url"]: dict(n["properties"])
                for n in store.read("graph_nodes") if n["label"] == "Document"}
    finally:
        store.close()
    assert docs[A_URL]["status"] == "ok" and docs[B_URL]["status"] == "ok", sorted(docs)
    a_id, b_id = docs[A_URL]["id"], docs[B_URL]["id"]

    traced = cli("trace", "p", "--id", a_id)
    assert b_id in {row["id"] for row in traced["downstream"]}
    assert traced["direct_reach"] == 1

    cli("rank", "p")
    store = open_store(graph_path(runs / "p"))
    try:
        scores = [float(r["pagerank"]) for r in store.read("pagerank_scores", {"limit": 1_000_000})]
    finally:
        store.close()
    assert scores and math.isclose(sum(scores), 1.0, abs_tol=1e-9)

    hosts = {path.split("/")[2] for path, _ in proxy.log if path.startswith("http://")}
    assert {A_HOST, B_HOST} <= hosts and f"www.{A_SECONDARY}" not in hosts
