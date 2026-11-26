"""News collection end to end over local HTTP servers (Requirements 8.1, 8.2, 11.2, 43.1, 46.1, 48.1, 48.3, 48.4).

A synthetic news site and a server shaped like the Wayback Machine's CDX,
availability and capture endpoints both run on 127.0.0.1. ``tracehound init``
and ``tracehound collect`` run through ``cli.main`` with the archive fallback
off and then on, with a seed URL and a link list. The fetcher's clock is a
fake clock so the per-host spacing costs no real time.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from tests.fakes.transport import FakeClock
from tests.fakes.wayback import CDX_HEADER, TIMESTAMP, article, html_listing, news_sitemap, rss
from tracehound.cli import main
from tracehound.collect import fetch as fetch_module
from tracehound.collect import wayback as wayback_module
from tracehound.collect.completeness import load_records
from tracehound.collect.fetch import user_agent
from tracehound.collect.wayback import reset_budgets
from tracehound.config import PrimarySettings, load_run_config, write_run_config
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path

pytestmark = pytest.mark.integration

MAX_PAGE_BYTES = 50_000


class _Server:
    """A ThreadingHTTPServer on 127.0.0.1 answering from ``route(path) -> (status, content type, body)``."""

    def __init__(self, route) -> None:  # noqa: ANN001
        self.route = route
        self.log: list[tuple[str, str]] = []   # (path with query, user agent)
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                server.log.append((self.path, self.headers.get("User-Agent", "")))
                status, ctype, body = server.route(self.path)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # noqa: ANN002
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> _Server:
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        self.httpd.shutdown()
        self.httpd.server_close()


def slug(name: str) -> str:
    return f"/news/harbour-board-{name}"


BLOCKED, PAYWALLED, BIG, GONE = slug("blocked"), slug("paywalled"), slug("big"), slug("gone")
SEED, UP, EXTRA = slug("seed"), slug("up"), slug("extra")
LISTED = [slug(f"a{i}") for i in range(1, 6)]


def site_routes(base: str):  # noqa: ANN201
    html, xml = "text/html; charset=utf-8", "application/xml"
    pages = {p: article(f"Harbour Board story {p.rsplit('-', 1)[1]}", "2025-03-03") for p in (*LISTED, UP, EXTRA)}
    pages[SEED] = article("Harbour Board seed story", "2025-03-05", [base + UP, base + BLOCKED])
    pages[PAYWALLED] = article("Harbour Board paywalled", "2025-03-03", extra="subscribe to keep reading")
    pages[BIG] = article("Harbour Board big", "2025-03-03", extra="padding " * 20_000)
    pages[BLOCKED] = article("Harbour Board blocked", "2025-03-03")
    pages["/filing"] = article("Harbour Board filing", "2025-03-02")
    listings = {
        "/robots.txt": ("text/plain", f"User-agent: *\nDisallow: {BLOCKED}\n".encode()),
        "/news-sitemap.xml": (xml, news_sitemap([base + p for p in (LISTED[0], BLOCKED, PAYWALLED, BIG)])),
        "/broken-sitemap.xml": (xml, b"<?xml version='1.0'?><urlset><url><loc>x</loc><url></urlset"),
        "/sitemap-index.xml": (xml, (f"<?xml version='1.0'?><sitemapindex xmlns='http://www.sitemaps.org/schemas/"
                                     f"sitemap/0.9'><sitemap><loc>{base}/sitemap-child.xml</loc><lastmod>2025-03-04"
                                     "</lastmod></sitemap></sitemapindex>").encode()),
        "/sitemap-child.xml": (xml, (f"<?xml version='1.0'?><urlset xmlns='http://www.sitemaps.org/schemas/"
                                     f"sitemap/0.9'><url><loc>{base}{LISTED[1]}</loc><lastmod>2025-03-04</lastmod>"
                                     "</url></urlset>").encode()),
        "/feed.rss": ("application/rss+xml", rss([base + LISTED[2]])),
        "/topics/harbour": (html, html_listing([base + LISTED[3]])),
    }

    def route(path: str):  # noqa: ANN202
        parts = urlsplit(path)
        if parts.path == "/search":
            first = parse_qs(parts.query).get("page", ["1"])[0] == "1"
            return 200, html, html_listing([base + LISTED[4]] if first else [])
        if parts.path in listings:
            return 200, *listings[parts.path]
        if parts.path in pages:
            return 200, html, pages[parts.path]
        return 404, "text/plain", b"not found"

    archived = {f"{base}/removed.rss": rss([base + GONE]), base + GONE: article("Harbour Board gone", "2025-03-04")}
    return route, archived


def wayback_routes(archived: dict[str, bytes]):  # noqa: ANN201
    def route(path: str):  # noqa: ANN202
        parts = urlsplit(path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if parts.path == "/cdx/search/cdx":
            rows = [["k", TIMESTAMP, query["url"], "text/html", "200", "D1", "1"]] if query["url"] in archived else []
            return 200, "application/json", json.dumps([CDX_HEADER, *rows] if rows else []).encode()
        if parts.path == "/wayback/available":
            snap = ({"closest": {"available": True, "status": "200", "timestamp": TIMESTAMP}}
                    if query["url"] in archived else {})
            return 200, "application/json", json.dumps({"archived_snapshots": snap}).encode()
        if parts.path.startswith("/web/") and "id_/" in path:
            original = path.split("id_/", 1)[1]
            if original in archived:
                return 200, "text/html", archived[original]
        return 404, "text/plain", b"not found"

    return route


def profile_toml(base: str) -> str:
    return f"""\
key = "local"
name = "Local Daily"
adapter = "news"
kind = "newspaper"
domains = ["127.0.0.1"]

[access]
status = "open"
min_interval_seconds = 1.0
paywall_markers = ["subscribe to keep reading"]

[discovery]
news_sitemap = ["{base}/news-sitemap.xml", "{base}/broken-sitemap.xml"]
sitemap_index = ["{base}/sitemap-index.xml"]
rss = ["{base}/feed.rss", "{base}/removed.rss"]
topic_pages = ["{base}/topics/harbour"]
site_search = ["{base}/search?q={{query}}&page={{page}}"]
article_url_pattern = "/news/harbour-board-"
"""


@pytest.fixture
def servers(monkeypatch):
    holder: dict[str, bytes] = {}
    site_route_box: list = []

    def site_route(path):  # noqa: ANN001, ANN202
        return site_route_box[0](path)

    with _Server(site_route) as site, _Server(wayback_routes(holder)) as archive:
        route, archived = site_routes(site.base)
        site_route_box.append(route)
        holder.update(archived)
        monkeypatch.setattr(wayback_module.WaybackClient, "CDX", f"{archive.base}/cdx/search/cdx")
        monkeypatch.setattr(wayback_module.WaybackClient, "AVAILABLE", f"{archive.base}/wayback/available")
        monkeypatch.setattr(wayback_module, "CAPTURE_URL", archive.base + "/web/{timestamp}id_/{original}")
        clock = FakeClock()
        monkeypatch.setattr(fetch_module, "SystemClock", lambda: clock)
        reset_budgets()
        yield site, archive
        reset_budgets()


def test_news_collection_end_to_end(tmp_path, monkeypatch, capsys, servers):
    """Listings, a seed and a link list are collected over HTTP with the archive fallback off and on: documents
    are read; robots, paywall, too_large and a malformed sitemap are recorded; archived documents appear only
    with the fallback on; no request names a robots-disallowed URL; every completeness record checks."""
    site, archive = servers
    base = site.base
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "local.toml").write_text(profile_toml(base), encoding="utf-8")
    link_list = tmp_path / "links.txt"
    link_list.write_text(f"{base}{LISTED[0]}\n{base}{EXTRA}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"

    def cli(*argv):  # noqa: ANN002, ANN202
        code = main(["--json", "--runs-dir", str(runs), *argv])
        return code, json.loads(capsys.readouterr().out)

    results = {}
    for name, extra in (("off", ()), ("on", ("--archive-fallback",))):
        code, envelope = cli("init", name, "--adapter", "news", "--topic", "t", "--subject", "Harbour Board",
                             "--start", "2025-03-01", "--end", "2025-03-07", "--sources", "local")
        assert code == ExitCode.OK, envelope["errors"]
        run_dir = runs / name
        config = load_run_config(run_dir / "run.toml")
        write_run_config(dataclasses.replace(
            config, primary=PrimarySettings(urls=(f"{base}/filing",)),
            collect=dataclasses.replace(config.collect, max_response_bytes=MAX_PAGE_BYTES, max_retries=0)),
            run_dir / "run.toml")
        code, envelope = cli("collect", name, "--seed", base + SEED, "--link-list", str(link_list),
                             "--add-missing", *extra)
        assert code == ExitCode.OK, envelope["errors"]
        results[name] = envelope["result"]
        if name == "off":
            archive_requests_when_off = len(archive.log)

        [record] = load_records(run_dir / "collect")[1].values()
        record.check()
        notes = [n for m in record.methods for n in m.notes]
        assert any("broken-sitemap.xml" in n and "not well-formed" in n for n in notes), notes
        store = open_store(graph_path(run_dir))
        try:
            nodes = store.read("graph_nodes")
        finally:
            store.close()
        docs = {urlsplit(p["canonical_url"]).path: p for p in (dict(n["properties"]) for n in nodes
                                                                  if n["label"] == "Document")}
        for path in (*LISTED, SEED, UP, EXTRA):
            assert docs[path]["status"] == "ok", path
        assert docs["/filing"]["type"] == "primary"
        assert (docs[PAYWALLED]["status"], docs[PAYWALLED]["reason"]) == ("unreadable", "paywall")
        assert docs[BIG]["reason"] == "too_large" and docs[BLOCKED]["reason"] == "robots"
        if name == "on":
            assert docs[GONE]["access"] == "archived"
        else:
            assert GONE not in docs

    off, on = results["off"]["sources"]["local"], results["on"]["sources"]["local"]
    for counts in (off, on):
        assert {"robots", "paywall", "too_large"} <= set(counts["unreadable"])
    assert off["read_archived"] == 0 and on["read_archived"] == 1
    assert results["off"]["archive_fallback"] is False and results["on"]["archive_fallback"] is True
    assert results["on"]["link_list"] and results["off"]["link_list"]

    ua = user_agent()
    assert all(agent == ua for _, agent in site.log + archive.log)
    site_paths = [unquote(urlsplit(p).path) for p, _ in site.log]
    assert BLOCKED not in site_paths and SEED in site_paths
    archive_text = " ".join(unquote(p) for p, _ in archive.log)
    assert BLOCKED not in archive_text and PAYWALLED not in archive_text
    assert any("removed.rss" in unquote(p) for p, _ in archive.log)
    assert archive_requests_when_off == 0
