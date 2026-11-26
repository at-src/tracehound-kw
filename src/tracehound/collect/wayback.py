"""The opt-in archive fallback: listings and pages read from the Internet Archive's Wayback Machine.

Off by default; turned on by ``collect.archive_fallback`` or ``--archive-fallback``
(Requirements 7.15, 48.2-48.10). Only the Internet Archive's public CDX and
availability APIs and its ``id_`` capture URLs are used, and every request goes
through the shared fetcher with the same honest user agent, so the Internet
Archive's own ``robots.txt``, the size and redirect caps, the cache and the
back-off all apply.

The hard line holds in every path here:

* A URL that the source's ``robots.txt`` disallows is never looked up: no CDX,
  availability or capture request names it, as a URL or as a prefix. It stays
  outcome ``robots``.
* A page that was not read directly because of an access control (paywall,
  login, bot check or CAPTCHA, robots) is never looked up in the archive, and
  a capture that shows a paywall, login, bot check or CAPTCHA is recorded as
  missing with that reason and its text is never used.
* Each source has a request budget per generation
  (``max_archive_requests_per_source``); once it is used, no further archive
  request is made and the cap is noted.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import re
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode, urlsplit

from lxml import etree

from tracehound.adapters.base import Unreadable
from tracehound.collect.fetch import AccessMarkers, FetchResult
from tracehound.collect.listings import (
    _decompress,
    read_html_listing,
    read_news_sitemap,
    read_rss,
    read_sitemap_index,
    xml_parser,
)
from tracehound.collect.records import ListingEntry

if TYPE_CHECKING:
    from tracehound.collect.fetch import Fetcher, Kind
    from tracehound.collect.records import Candidate, ExtractedDocument, MethodReport
    from tracehound.config import CollectSettings, Window
    from tracehound.profiles import SourceProfile

ARCHIVE_ELIGIBLE_STATUSES = frozenset({404, 410})   # plus every 5xx after back-off; 403 is an access control
ARCHIVE_INELIGIBLE_OUTCOMES = frozenset({"paywall", "login", "bot_check", "robots", "too_large",
                                         "too_many_redirects", "budget", "network", "offline_miss"})
ACCESS_OUTCOMES = frozenset({"paywall", "login", "bot_check"})
WAYBACK_METHOD = "wayback"
ARCHIVED = "archived"
CAP_NOTE = "archive request cap reached"
CAPTURE_URL = "https://web.archive.org/web/{timestamp}id_/{original}"

_METACHARS = frozenset(".^$*+?{}[]()|")
_QUANTIFIERS = frozenset("*?{")


# ---------------------------------------------------------------------------
# Eligibility and budget
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Capture:
    original: str
    timestamp: str
    status: int
    digest: str


class RequestBudget:
    """A thread-safe count of archive requests; ``take`` answers False once ``limit`` are used."""

    def __init__(self, limit: int) -> None:
        self.limit = max(0, int(limit))
        self.used = 0
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            if self.used >= self.limit:
                return False
            self.used += 1
            return True

    @property
    def exhausted(self) -> bool:
        with self._lock:
            return self.used >= self.limit


class BudgetBook:
    """The archive budgets of one ``collect`` run: one ``RequestBudget`` per (profile, generation).

    ``collect`` creates a new book for every invocation and hangs it on the
    fetcher as ``archive_budgets``, so two runs in one process never share a
    budget. Requirement 48.9.
    """

    def __init__(self) -> None:
        self._budgets: dict[tuple[str, int], RequestBudget] = {}
        self._lock = threading.Lock()

    def get(self, profile_key: str, generation: int, settings: CollectSettings) -> RequestBudget:
        with self._lock:
            budget = self._budgets.get((profile_key, generation))
            if budget is None:
                budget = RequestBudget(settings.max_archive_requests_per_source)
                self._budgets[(profile_key, generation)] = budget
            return budget


_BOOK_LOCK = threading.Lock()


def budgets_of(fetcher: Any) -> BudgetBook:
    """The fetcher's ``archive_budgets`` book, created on first use when ``collect`` did not set one."""
    with _BOOK_LOCK:
        book = getattr(fetcher, "archive_budgets", None)
        if not isinstance(book, BudgetBook):
            book = BudgetBook()
            fetcher.archive_budgets = book
        return book


def budget_for(profile_key: str, fetcher: Any, settings: CollectSettings) -> RequestBudget:
    """The one shared archive budget for a source in the fetcher's generation, within one collect run.
    Requirement 48.9."""
    return budgets_of(fetcher).get(profile_key, fetcher.generation, settings)


def _bare_host(host: str) -> str:
    host = host.strip().lower().rstrip(".")
    for prefix in ("www.", "m."):
        if host.startswith(prefix) and "." in host[len(prefix):]:
            return host[len(prefix):]
    return host


def on_own_domains(url: str, profile: SourceProfile) -> bool:
    """True when ``url``'s host (``www.`` or ``m.`` stripped, port ignored) is one of the profile's own domains.

    A profile with no domains (the seeds profile) owns no host. Requirement 48.4.
    """
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return False
    return bool(host) and _bare_host(host) in {_bare_host(d) for d in profile.domains if d.strip()}


def fallback_applies(result: FetchResult, settings: CollectSettings) -> bool:
    """True when a failed direct read may be looked up in the archive. Requirements 48.2, 48.4, 48.5.

    Only a timeout, or an HTTP error with status 404, 410 or any 5xx (after
    back-off), is eligible; a 403 and the other access controls, robots, caps,
    network errors and offline misses never are, and a result that already
    came from the archive is not looked up again.
    """
    if not settings.archive_fallback or result.via_archive:
        return False
    if result.outcome in ARCHIVE_INELIGIBLE_OUTCOMES:
        return False
    if result.outcome == "timeout":
        return True
    if result.outcome == "http_error" and result.status is not None:
        return result.status in ARCHIVE_ELIGIBLE_STATUSES or 500 <= result.status <= 599
    return False


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


def _day(value: datetime.date) -> str:
    return value.strftime("%Y%m%d")


class WaybackClient:
    """CDX, availability and capture requests through the shared fetcher, each one counted in ``budget``."""

    CDX = "https://web.archive.org/cdx/search/cdx"
    AVAILABLE = "https://archive.org/wayback/available"

    def __init__(self, fetcher: Fetcher, settings: CollectSettings, budget: RequestBudget) -> None:
        self.fetcher = fetcher
        self.settings = settings
        self.budget = budget

    def _get(self, url: str, kind: Kind, markers: AccessMarkers | None = None) -> FetchResult | None:
        if not self.budget.take():
            return None
        return self.fetcher.fetch(url, kind=kind, host_interval=self.settings.archive_min_interval_seconds,
                                  markers=markers)

    def _json(self, url: str) -> Any | None:
        result = self._get(url, "api")
        if result is None or result.outcome != "ok" or not result.body:
            return None
        try:
            return json.loads(result.body.decode("utf-8", errors="replace"))
        except ValueError:
            return None

    def captures(self, url: str, window: Window, *, prefix: bool = False, limit: int = 500) -> list[Capture]:
        """Status-200 captures of ``url`` (or of every URL under it) within the window, a day either side."""
        if self.fetcher.disallowed(url):
            return []
        params = {"url": url, "output": "json",
                  "from": _day(window.start - datetime.timedelta(days=1)),
                  "to": _day(window.end + datetime.timedelta(days=1)),
                  "filter": "statuscode:200", "collapse": "digest", "limit": str(limit)}
        if prefix:
            params["matchType"] = "prefix"
        rows = self._json(f"{self.CDX}?{urlencode(params)}")
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], list):
            return []
        header = [str(h) for h in rows[0]]
        try:
            i_ts, i_orig, i_status, i_digest = (header.index(n) for n in ("timestamp", "original", "statuscode",
                                                                         "digest"))
        except ValueError:
            return []
        out: list[Capture] = []
        for row in rows[1:]:
            if not isinstance(row, list) or len(row) < len(header):
                continue
            try:
                status = int(row[i_status])
            except (TypeError, ValueError):
                continue
            timestamp, original = str(row[i_ts]), str(row[i_orig])
            if status == 200 and re.fullmatch(r"\d{8,14}", timestamp) and original:
                out.append(Capture(original, timestamp, status, str(row[i_digest])))
        return sorted(out, key=lambda c: (c.timestamp, c.digest))

    def closest(self, url: str, when: datetime.date) -> Capture | None:
        """The availability API's closest status-200 capture of ``url`` to ``when``."""
        if self.fetcher.disallowed(url):
            return None
        data = self._json(f"{self.AVAILABLE}?{urlencode({'url': url, 'timestamp': _day(when)})}")
        if not isinstance(data, dict):
            return None
        snapshots = data.get("archived_snapshots")
        closest = snapshots.get("closest") if isinstance(snapshots, dict) else None
        if not isinstance(closest, dict) or not closest.get("available"):
            return None
        timestamp = str(closest.get("timestamp") or "")
        try:
            status = int(closest.get("status") or 0)
        except (TypeError, ValueError):
            return None
        if status != 200 or not re.fullmatch(r"\d{8,14}", timestamp):
            return None
        return Capture(url, timestamp, status, "")

    def read(self, capture: Capture, kind: Kind, *, markers: AccessMarkers | None = None) -> FetchResult:
        """The capture as first archived (``id_``), marked ``via_archive``; links resolve against the original.

        ``markers`` default to none, but CAPTCHA forms are always checked.
        """
        if self.fetcher.disallowed(capture.original):
            return FetchResult.missing(capture.original, "robots", "disallowed by robots.txt")
        url = CAPTURE_URL.format(timestamp=capture.timestamp, original=capture.original)
        result = self._get(url, kind, markers if markers is not None else AccessMarkers())
        if result is None:
            return dataclasses.replace(FetchResult.missing(url, "budget", CAP_NOTE), via_archive=True)
        final = capture.original if result.outcome == "ok" else result.final_url
        return dataclasses.replace(result, final_url=final, via_archive=True)


# ---------------------------------------------------------------------------
# Listings
# ---------------------------------------------------------------------------


def literal_prefix(pattern: str) -> str:
    """The literal text at the start of a regular expression, before its first metacharacter.

    Empty when the pattern has a top-level alternation. A character followed by
    a quantifier is not part of the prefix.
    """
    if _top_level_alternation(pattern):
        return ""
    text = pattern[1:] if pattern.startswith("^") else pattern
    out: list[str] = []
    i = 0
    while i < len(text):
        char = text[i]
        if char == "\\":
            if i + 1 < len(text) and not text[i + 1].isalnum():
                literal, step = text[i + 1], 2
            else:
                break
        elif char in _METACHARS:
            break
        else:
            literal, step = char, 1
        if i + step < len(text) and text[i + step] in _QUANTIFIERS:
            break
        out.append(literal)
        i += step
    return "".join(out)


def _top_level_alternation(pattern: str) -> bool:
    depth, i, in_class = 0, 0, False
    while i < len(pattern):
        char = pattern[i]
        if char == "\\":
            i += 2
            continue
        if in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "|" and depth == 0:
            return True
        i += 1
    return False


def prefix_urls(profile: SourceProfile, pattern: str) -> list[str]:
    """Absolute URL prefixes on the profile's domains from the fixed start of ``article_url_pattern``."""
    prefix = literal_prefix(pattern)
    if prefix.startswith(("http://", "https://")):
        host = (urlsplit(prefix).hostname or "").lower()
        domains = {d.lower() for d in profile.domains}
        return [prefix] if host in domains and urlsplit(prefix).path else []
    if prefix.startswith("/"):
        return [f"https://{domain}{prefix}" for domain in profile.domains]
    return []


class _CaptureFetcher:
    """A fetcher shim so the listing readers parse capture bodies under the original URLs."""

    def __init__(self, fetcher: Fetcher, client: WaybackClient, window: Window,
                 preloaded: dict[str, FetchResult]) -> None:
        self.fetcher = fetcher
        self.client = client
        self.window = window
        self.preloaded = preloaded
        self.settings = fetcher.settings

    def disallowed(self, url: str) -> bool:
        return self.fetcher.disallowed(url)

    def fetch(self, url: str, *, kind: Kind, host_interval: float | None = None,  # noqa: ARG002
              markers: AccessMarkers | None = None) -> FetchResult:  # noqa: ARG002
        if url in self.preloaded:
            return self.preloaded[url]
        if self.fetcher.disallowed(url):
            return FetchResult.missing(url, "robots", "disallowed by robots.txt")
        capture = self.client.closest(url, self.window.end)
        if capture is None:
            return FetchResult.missing(url, "http_error", "no archived capture")
        return dataclasses.replace(self.client.read(capture, "listing"), url=url)


def _listing_kind(body: bytes, settings: CollectSettings) -> str:
    data = _decompress(body, settings.max_listing_bytes)
    if data is None:
        return "html"
    try:
        root = etree.fromstring(data.lstrip(b"\xef\xbb\xbf \t\r\n"), xml_parser())
    except (etree.XMLSyntaxError, ValueError):
        return "html"
    if root is None or not isinstance(root.tag, str):
        return "html"
    name = etree.QName(root.tag).localname.lower()
    if name == "urlset":
        return "urlset"
    if name == "sitemapindex":
        return "sitemapindex"
    if name in ("rss", "feed", "rdf"):
        return "feed"
    return "html"


def wayback_listing_entries(profile: SourceProfile, failures: list[FetchResult], window: Window,
                            settings: CollectSettings, fetcher: Fetcher,
                            report: MethodReport) -> Iterator[ListingEntry]:
    """Entries from archived captures of the source's failed listings. Requirements 48.2, 48.3, 48.9.

    Each eligible failed listing is read from its captures within the window,
    with the same listing readers. When no capture gives an entry, a CDX prefix
    query on the fixed start of the profile's ``article_url_pattern`` (when
    robots.txt allows that prefix) lists archived article URLs matching the
    pattern. A URL disallowed by the source's robots.txt is never named in a
    request; entries for such URLs are still returned so they are counted, and
    reading them records outcome ``robots`` without a request.
    """
    budget = budget_for(profile.key, fetcher, settings)
    client = WaybackClient(fetcher, settings, budget)
    table = profile.adapter_section.get("discovery", {}) or {}
    pattern_text = table.get("article_url_pattern")
    pattern = re.compile(pattern_text) if isinstance(pattern_text, str) and pattern_text else None
    found = 0

    for failure in failures:
        if not fallback_applies(failure, settings) or fetcher.disallowed(failure.url):
            continue
        for capture in client.captures(failure.url, window):
            fetched = client.read(capture, "listing")
            if fetched.outcome != "ok" or fetched.body is None:
                if fetched.outcome != "budget":
                    report.listings_tried += 1
                    report.listings_failed += 1
                    report.notes.append(f"{failure.url} capture {capture.timestamp}: {fetched.outcome}")
                continue
            shim = _CaptureFetcher(fetcher, client, window, {failure.url: dataclasses.replace(fetched,
                                                                                             url=failure.url)})
            kind = _listing_kind(fetched.body, settings)
            ignored: list[FetchResult] = []
            entries: Iterator[ListingEntry]
            if kind == "urlset":
                entries = read_news_sitemap(shim, failure.url, settings, report, ignored)  # type: ignore[arg-type]
            elif kind == "sitemapindex":
                entries = read_sitemap_index(shim, failure.url, window, settings, report, ignored)  # type: ignore[arg-type]
            elif kind == "feed":
                entries = read_rss(shim, failure.url, settings, report, ignored)  # type: ignore[arg-type]
            elif pattern is not None:
                entries = read_html_listing(shim, failure.url, pattern, settings, report, ignored)  # type: ignore[arg-type]
            else:
                report.notes.append(f"{failure.url}: no article_url_pattern; archived HTML listing not read")
                continue
            for entry in entries:
                found += 1
                yield entry

    if found == 0 and pattern is not None and isinstance(pattern_text, str):
        seen: set[str] = set()
        for prefix in prefix_urls(profile, pattern_text):
            if fetcher.disallowed(prefix) or budget.exhausted:
                continue
            report.listings_tried += 1
            for capture in client.captures(prefix, window, prefix=True):
                if capture.original in seen or not pattern.search(capture.original):
                    continue
                seen.add(capture.original)
                yield ListingEntry(url=capture.original, date=None, title=None, listing_url=client.CDX)

    if budget.exhausted and CAP_NOTE not in report.notes:
        report.notes.append(CAP_NOTE)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

DirectRead = Callable[..., "ExtractedDocument | Unreadable"]


def read_with_fallback(candidate: Candidate, profile: SourceProfile, window: Window, fetcher: Fetcher,
                       settings: CollectSettings, direct_read: DirectRead, *,
                       markers: AccessMarkers | None = None) -> ExtractedDocument | Unreadable:
    """Read a page directly, and from its archived capture when the direct read failed for an eligible reason.

    ``direct_read(candidate, profile, window, fetcher)`` reads the page;
    ``direct_read(candidate, profile, window, fetcher, fetched)`` extracts an
    already fetched capture. A document read directly has access ``direct``;
    one read from a capture has access ``archived`` and keeps the original URL
    and canonical URL, with its date from page metadata, never from the capture
    timestamp. A page whose host is not one of the profile's own domains is
    never looked up. Requirements 7.15, 48.2-48.10.
    """
    if fetcher.disallowed(candidate.url):
        return Unreadable(candidate, "robots")
    direct = direct_read(candidate, profile, window, fetcher)
    if not isinstance(direct, Unreadable):
        return dataclasses.replace(direct, access="direct") if direct.access == ARCHIVED else direct
    if (direct.fetch_result is None or not fallback_applies(direct.fetch_result, settings)
            or not on_own_domains(candidate.url, profile)):
        return direct

    def missed() -> Unreadable:
        return Unreadable(candidate, direct.reason, direct.fetch_result, archive_missed=True)

    budget = budget_for(profile.key, fetcher, settings)
    if budget.exhausted:
        return missed()
    client = WaybackClient(fetcher, settings, budget)
    when = candidate.listed_date or window.end
    capture = client.closest(candidate.url, when)
    if capture is None or (candidate.listed_date is not None and capture.timestamp[:8] < _day(when)):
        return missed()
    fetched = client.read(capture, "page", markers=markers)
    if fetched.outcome in ACCESS_OUTCOMES:
        return Unreadable(candidate, fetched.outcome, fetched, archive_missed=True)
    if fetched.outcome != "ok" or fetched.body is None:
        return missed()
    archived = direct_read(candidate, profile, window, fetcher, fetched)
    if isinstance(archived, Unreadable):
        return missed()
    return dataclasses.replace(archived, access=ARCHIVED)


__all__ = [
    "ARCHIVE_ELIGIBLE_STATUSES", "ARCHIVE_INELIGIBLE_OUTCOMES", "BudgetBook", "CAP_NOTE", "Capture", "RequestBudget",
    "WaybackClient", "budget_for", "fallback_applies", "literal_prefix", "on_own_domains", "prefix_urls",
    "read_with_fallback",
    "wayback_listing_entries",
]
