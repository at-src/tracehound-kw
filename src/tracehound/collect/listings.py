"""Listing readers: news sitemaps, sitemap indexes, RSS and Atom feeds, and HTML listing pages.

These readers are shared by any adapter that discovers documents from a
site's own listings (Requirements 8.3, 8.7, 15.1-15.6). They hold no
domain rules: each returns ``ListingEntry`` values (URL, date when the
listing gives one, title when it gives one) and leaves window, relevance and
cap decisions to the caller.

Every read goes through the shared fetcher with kind ``"listing"``. A URL that
``robots.txt`` disallows is noted on the method report and never requested.
A listing that cannot be fetched is counted in ``report.listings_failed`` and
its ``FetchResult`` is appended to ``failures``, so a later archive fallback
can try it. A listing that is malformed, oversized (fetch outcome
``too_large``) or larger than the size cap once decompressed is counted as
failed and never raises (Requirements 37.2, 37.3).

XML is parsed with a hardened parser: no entity resolution, no network access,
no huge trees and no recovery from malformed input.
"""

from __future__ import annotations

import datetime
import email.utils
import re
import zlib
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from urllib.parse import quote_plus, urljoin, urlsplit

from lxml import etree
from lxml import html as lxml_html

from tracehound.collect.records import ListingEntry

if TYPE_CHECKING:
    from tracehound.collect.fetch import Fetcher, FetchResult
    from tracehound.collect.records import MethodReport
    from tracehound.config import CollectSettings, Subject, Window

CanFetch = Callable[[], bool]

_GZIP_MAGIC = b"\x1f\x8b"


def xml_parser() -> etree.XMLParser:
    """A parser that resolves no entities, reads nothing from the network and refuses malformed input."""
    return etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, recover=False)


# ---------------------------------------------------------------------------
# Fetching and parsing helpers
# ---------------------------------------------------------------------------


def _fetch(fetcher: Fetcher, url: str, report: MethodReport, failures: list[FetchResult],
           can_fetch: CanFetch | None, host_interval: float | None) -> bytes | None:
    """The body of one listing, or None after recording why it could not be read."""
    if fetcher.disallowed(url):
        report.notes.append(f"robots.txt disallows {url}; not requested")
        return None
    if can_fetch is not None and not can_fetch():
        return None
    report.listings_tried += 1
    result = fetcher.fetch(url, kind="listing", host_interval=host_interval)
    if result.outcome == "robots":
        report.notes.append(f"robots.txt disallows {url}; not requested")
        return None
    if result.outcome != "ok" or result.body is None:
        report.listings_failed += 1
        report.notes.append(f"{url}: {result.outcome} ({result.reason})")
        failures.append(result)
        return None
    return result.body


def _decompress(body: bytes, limit: int) -> bytes | None:
    """Gunzip a gzip body without ever holding more than ``limit`` bytes; None when it is larger or broken."""
    if not body.startswith(_GZIP_MAGIC):
        return body
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        out = inflater.decompress(body, limit + 1)
    except zlib.error:
        return None
    if len(out) > limit or inflater.unconsumed_tail:
        return None
    return out


def _parse_xml(body: bytes, url: str, settings: CollectSettings, report: MethodReport) -> Any | None:
    data = _decompress(body, settings.max_listing_bytes)
    if data is None:
        report.listings_failed += 1
        report.notes.append(f"{url}: listing is larger than the size cap or not valid gzip")
        return None
    try:
        root = etree.fromstring(data.lstrip(b"\xef\xbb\xbf \t\r\n"), xml_parser())
    except (etree.XMLSyntaxError, ValueError) as exc:
        report.listings_failed += 1
        report.notes.append(f"{url}: listing is not well-formed XML ({exc.__class__.__name__})")
        return None
    if root is None:
        report.listings_failed += 1
        report.notes.append(f"{url}: listing is empty")
        return None
    return root


def _local(element: Any) -> str:
    tag = element.tag
    if not isinstance(tag, str):
        return ""
    return etree.QName(tag).localname.lower()


def _children(element: Any, name: str) -> list[Any]:
    return [c for c in element if _local(c) == name]


def _child_text(element: Any, *names: str) -> str | None:
    """Text of the first direct or nested child whose local name is one of ``names``."""
    for name in names:
        for node in element.iter():
            if node is not element and _local(node) == name:
                text = "".join(node.itertext()).strip()
                if text:
                    return text
    return None


def parse_date(value: str | None) -> datetime.date | None:
    """An ISO 8601 date or date-time, or an RFC 822 date; a ``datetime`` when a time is given, else a ``date``."""
    if not value:
        return None
    text = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return datetime.date.fromisoformat(text)
        except ValueError:
            return None
    iso = text.replace("Z", "+00:00").replace("z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(iso)
    except ValueError:
        pass
    try:
        return email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        pass
    match = re.match(r"(\d{4}-\d{2}-\d{2})", text)
    if match:
        try:
            return datetime.date.fromisoformat(match.group(1))
        except ValueError:
            return None
    return None


def _clean_title(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = " ".join(text.split())
    return cleaned or None


def _http_url(url: str | None) -> bool:
    if not url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------


def _urlset_entries(root: Any, listing_url: str) -> Iterator[ListingEntry]:
    for node in _children(root, "url"):
        loc = _child_text(node, "loc")
        if not _http_url(loc):
            continue
        date = parse_date(_child_text(node, "publication_date") or _child_text(node, "lastmod"))
        yield ListingEntry(url=loc.strip(), date=date, title=_clean_title(_child_text(node, "title")),
                           listing_url=listing_url)


def read_news_sitemap(fetcher: Fetcher, url: str, settings: CollectSettings, report: MethodReport,
                      failures: list[FetchResult], *, can_fetch: CanFetch | None = None,
                      host_interval: float | None = None) -> Iterator[ListingEntry]:
    """Entries of a news sitemap: ``<url><loc>``, ``<news:publication_date>`` and ``<news:title>``.

    Element names are matched by local name, so any namespace prefix works.
    Requirements 15.1, 37.2, 37.3.
    """
    body = _fetch(fetcher, url, report, failures, can_fetch, host_interval)
    if body is None:
        return
    root = _parse_xml(body, url, settings, report)
    if root is None:
        return
    first = True
    for entry in _urlset_entries(root, url):
        yield replace(entry, new_listing_fetches=1) if first else entry
        first = False


def read_sitemap_index(fetcher: Fetcher, url: str, window: Window, settings: CollectSettings,
                       report: MethodReport, failures: list[FetchResult], depth: int = 0, *,
                       can_fetch: CanFetch | None = None,
                       host_interval: float | None = None) -> Iterator[ListingEntry]:
    """Entries reached from a sitemap index, following child sitemaps up to ``max_sitemap_depth``.

    A child whose ``<lastmod>`` date is before the window start is skipped. A
    leaf ``<urlset>`` entry takes its date from ``<lastmod>`` (or a news
    publication date when present). The first entry after each fetch carries
    the number of listing fetches made since the previous entry in
    ``new_listing_fetches``. Requirements 15.2, 37.2, 37.3.
    """
    pending = [0]

    def walk(target: str, level: int) -> Iterator[ListingEntry]:
        body = _fetch(fetcher, target, report, failures, can_fetch, host_interval)
        if body is None:
            return
        pending[0] += 1
        root = _parse_xml(body, target, settings, report)
        if root is None:
            return
        name = _local(root)
        if name == "urlset":
            for entry in _urlset_entries(root, target):
                if pending[0]:
                    entry = replace(entry, new_listing_fetches=pending[0])
                    pending[0] = 0
                yield entry
            return
        if name != "sitemapindex":
            report.listings_failed += 1
            report.notes.append(f"{target}: not a sitemap or sitemap index")
            return
        if level >= settings.max_sitemap_depth:
            report.notes.append(f"{target}: child sitemaps not followed (depth limit {settings.max_sitemap_depth})")
            return
        for child in _children(root, "sitemap"):
            loc = _child_text(child, "loc")
            if not _http_url(loc):
                continue
            lastmod = parse_date(_child_text(child, "lastmod"))
            if lastmod is not None and _local_date(lastmod, window) < window.start:
                continue
            yield from walk(loc.strip(), level + 1)

    yield from walk(url, depth)


def _local_date(value: datetime.date, window: Window) -> datetime.date:
    return to_local_date(value, window.timezone)


def to_local_date(value: datetime.date, timezone: str) -> datetime.date:
    """The calendar date of ``value`` in ``timezone``; a naive date-time is taken as UTC."""
    if isinstance(value, datetime.datetime):
        import zoneinfo  # noqa: PLC0415

        aware = value if value.tzinfo is not None else value.replace(tzinfo=datetime.timezone.utc)
        return aware.astimezone(zoneinfo.ZoneInfo(timezone)).date()
    return value


def read_rss(fetcher: Fetcher, url: str, settings: CollectSettings, report: MethodReport,
             failures: list[FetchResult], *, can_fetch: CanFetch | None = None,
             host_interval: float | None = None) -> Iterator[ListingEntry]:
    """Entries of an RSS feed (``<item>``: link, pubDate, title) or an Atom feed
    (``<entry>``: ``<link href>``, published or updated, title). Requirements 15.3, 37.2, 37.3."""
    body = _fetch(fetcher, url, report, failures, can_fetch, host_interval)
    if body is None:
        return
    root = _parse_xml(body, url, settings, report)
    if root is None:
        return
    first = True
    for node in root.iter():
        name = _local(node)
        if name == "item":
            link = _child_text(node, "link")
            date = parse_date(_child_text(node, "pubdate", "date"))
        elif name == "entry":
            link = None
            for candidate in _children(node, "link"):
                rel = (candidate.get("rel") or "alternate").lower()
                if rel == "alternate" and candidate.get("href"):
                    link = candidate.get("href")
                    break
            date = parse_date(_child_text(node, "published", "updated"))
        else:
            continue
        if link is not None:
            link = urljoin(url, link.strip())
        if not _http_url(link):
            continue
        entry = ListingEntry(url=link, date=date, title=_clean_title(_child_text(node, "title")),
                             listing_url=url, new_listing_fetches=1 if first else 0)
        first = False
        yield entry


def read_html_listing(fetcher: Fetcher, url: str, pattern: str | re.Pattern[str], settings: CollectSettings,
                      report: MethodReport, failures: list[FetchResult], *, can_fetch: CanFetch | None = None,
                      host_interval: float | None = None) -> Iterator[ListingEntry]:
    """Links on an HTML listing page (topic, archive or site search page) whose absolute URL matches ``pattern``.

    The anchor text is the title; HTML listings give no date. Each URL is
    returned once per page. Requirements 15.4-15.6, 37.2, 37.3.
    """
    compiled = re.compile(pattern) if isinstance(pattern, str) else pattern
    body = _fetch(fetcher, url, report, failures, can_fetch, host_interval)
    if body is None:
        return
    if len(body) > settings.max_listing_bytes:
        report.listings_failed += 1
        report.notes.append(f"{url}: listing is larger than the size cap")
        return
    try:
        root = lxml_html.fromstring(body)
    except (etree.ParserError, etree.XMLSyntaxError, ValueError) as exc:
        report.listings_failed += 1
        report.notes.append(f"{url}: listing page cannot be parsed ({exc.__class__.__name__})")
        return
    seen: set[str] = set()
    first = True
    for anchor in root.iter("a"):
        href = anchor.get("href")
        if not href:
            continue
        absolute = urljoin(url, href.strip()).split("#", 1)[0]
        if not _http_url(absolute) or absolute in seen or not compiled.search(absolute):
            continue
        seen.add(absolute)
        yield ListingEntry(url=absolute, date=None, title=_clean_title(anchor.text_content()),
                           listing_url=url, new_listing_fetches=1 if first else 0)
        first = False


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


def expand_archive_template(template: str, window: Window) -> list[str]:
    """One URL per day of the window with ``{yyyy}``, ``{mm}`` and ``{dd}`` filled in; repeats removed.

    A template without ``{dd}`` (a monthly archive) gives one URL per month.
    Requirement 15.5.
    """
    out: dict[str, None] = {}
    day = window.start
    while day <= window.end:
        url = (template.replace("{yyyy}", f"{day.year:04d}").replace("{mm}", f"{day.month:02d}")
               .replace("{dd}", f"{day.day:02d}"))
        out.setdefault(url, None)
        day += datetime.timedelta(days=1)
    return list(out)


def search_terms(subject: Subject) -> list[str]:
    """The subject's name and aliases, repeats (ignoring case and spacing) removed, in order."""
    terms: list[str] = []
    seen: set[str] = set()
    for term in (subject.name, *subject.aliases):
        key = " ".join(term.split()).casefold()
        if key and key not in seen:
            seen.add(key)
            terms.append(" ".join(term.split()))
    return terms


def expand_site_search(template: str, subject: Subject, max_pages: int) -> list[tuple[str, int, str]]:
    """``(term, page, url)`` for each search term and page 1..``max_pages``, terms URL-encoded.

    A template without ``{page}`` gives page 1 only. The caller stops a term at
    the first page that adds no new article link. Requirement 15.6.
    """
    pages = range(1, max_pages + 1) if "{page}" in template else range(1, min(1, max_pages) + 1)
    out: list[tuple[str, int, str]] = []
    for term in search_terms(subject):
        for page in pages:
            url = template.replace("{query}", quote_plus(term)).replace("{page}", str(page))
            out.append((term, page, url))
    return out


__all__ = [
    "CanFetch", "expand_archive_template", "expand_site_search", "parse_date", "read_html_listing",
    "read_news_sitemap", "read_rss", "read_sitemap_index", "search_terms", "to_local_date", "xml_parser",
]
