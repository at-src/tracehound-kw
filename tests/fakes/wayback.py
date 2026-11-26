"""A fake transport for a synthetic site and the Wayback CDX, availability and capture endpoints."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from urllib.parse import parse_qs, unquote, urlsplit

from tests.fakes.transport import FakeTransport, Reply, Request, response

WAYBACK_HOSTS = ("web.archive.org", "archive.org")
CDX_HEADER = ["urlkey", "timestamp", "original", "mimetype", "statuscode", "digest", "length"]
TIMESTAMP = "20250307120000"


class SiteTransport(FakeTransport):
    """Answers the Wayback endpoints from ``archived`` (original URL -> capture body), other URLs from
    ``site(url)`` when it returns a reply, and everything else from the ``FakeTransport`` table."""

    def __init__(self, clock, *, site: Callable[[str], Reply | None] | None = None,  # noqa: ANN001
                 archived: dict[str, bytes] | None = None) -> None:
        super().__init__(clock)
        self.site = site
        self.archived = dict(archived or {})

    def get(self, url, *, headers, max_bytes, max_redirects, timeout):  # noqa: ANN001, ANN201
        parts = urlsplit(url)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        json_type = {"Content-Type": "application/json"}
        if parts.hostname == "web.archive.org" and parts.path == "/cdx/search/cdx":
            self._log(url, headers, max_bytes)
            wanted = query["url"]
            prefix = query.get("matchType") == "prefix"
            rows = [["k", TIMESTAMP, orig, "text/html", "200", f"D{orig}", "1"] for orig in sorted(self.archived)
                    if (orig.startswith(wanted) if prefix else orig == wanted)]
            return response(200, json.dumps([CDX_HEADER, *rows] if rows else []).encode(), json_type, url=url)
        if parts.hostname == "archive.org" and parts.path == "/wayback/available":
            self._log(url, headers, max_bytes)
            snap = ({"closest": {"available": True, "status": "200", "timestamp": TIMESTAMP}}
                    if query["url"] in self.archived else {})
            return response(200, json.dumps({"archived_snapshots": snap}).encode(), json_type, url=url)
        if parts.hostname == "web.archive.org" and parts.path.startswith("/web/"):
            self._log(url, headers, max_bytes)
            original = url.split("/web/", 1)[1].split("id_/", 1)[1]
            body = self.archived.get(original)
            return response(200, body, url=url) if body is not None else response(404, b"", url=url)
        if self.site is not None:
            reply = self.site(url)
            if reply is not None:
                self._log(url, headers, max_bytes)
                if isinstance(reply, Exception):
                    raise reply
                return reply() if callable(reply) else reply
        return super().get(url, headers=headers, max_bytes=max_bytes, max_redirects=max_redirects, timeout=timeout)

    def _log(self, url: str, headers, max_bytes: int) -> None:  # noqa: ANN001
        self.requests.append(Request(url, dict(headers), self.clock.now(), max_bytes))


def wayback_targets(url: str) -> list[str]:
    """The source URLs a Wayback request names: the CDX or availability ``url`` parameter, or the capture's
    original URL. Empty for any other request (including the archive's robots.txt)."""
    parts = urlsplit(url)
    if parts.hostname not in WAYBACK_HOSTS or parts.path == "/robots.txt":
        return []
    if parts.path.startswith("/web/"):
        return [unquote(url.split("/web/", 1)[1].split("id_/", 1)[1])]
    return [v for v in parse_qs(parts.query).get("url", [])]


def article(title: str, date: str, links=(), extra: str = "") -> bytes:  # noqa: ANN001
    """A synthetic article page with enough text to be read in full; the text differs with the title."""
    words = [hashlib.sha1(f"{title}:{i}".encode()).hexdigest()[:7] for i in range(96)]
    filler = " ".join(f"Sentence {i} notes {' '.join(words[i * 12:(i + 1) * 12])}." for i in range(8))
    anchors = " ".join(f'<a href="{u}">source {i}</a>' for i, u in enumerate(links))
    return (f"<html><head><title>{title}</title>"
            f"<meta property=\"article:published_time\" content=\"{date}T10:00:00+00:00\"></head>"
            f"<body><article><h1>{title}</h1><p>{filler} {extra} See {anchors}.</p><p>{filler}</p></article>"
            "</body></html>").encode()


def rss(urls, date: str = "Mon, 03 Mar 2025 10:00:00 +0000") -> bytes:  # noqa: ANN001
    items = "".join(f"<item><title>Harbour Board item {i}</title><link>{u}</link><pubDate>{date}</pubDate></item>"
                    for i, u in enumerate(urls))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>{items}</channel></rss>'.encode()


def news_sitemap(urls, date: str = "2025-03-03") -> bytes:  # noqa: ANN001
    entries = "".join(f"<url><loc>{u}</loc><news:news><news:publication_date>{date}</news:publication_date>"
                      f"<news:title>Harbour Board item {i}</news:title></news:news></url>" for i, u in enumerate(urls))
    return ('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            f'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">{entries}</urlset>').encode()


def html_listing(urls) -> bytes:  # noqa: ANN001
    items = "".join(f'<li><a href="{u}">Harbour Board item {i}</a></li>' for i, u in enumerate(urls))
    return f"<html><head><title>List</title></head><body><ul>{items}</ul></body></html>".encode()
