"""Primary documents: filings, statements and datasets that coverage cites (Requirements 7.11, 11.1-11.6).

The URLs in ``[primary] urls``, and each ``[[statements]] primary_url``, are fetched once during collect through the
shared fetcher and read with an extraction hook. Each becomes a Document of
type ``primary`` that is not counted in coverage figures, with status ``ok``
or ``unreadable`` and the reason; an unreadable primary document is kept so
coverage can still cite it.

Its Source is the ``[[cited_sources]]`` entry whose domains hold the host, or
otherwise a site source keyed ``site_<host>`` (``www.`` removed, dots as
underscores) that is outside the corpus.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from tracehound.collect.autoprofile import is_primary_domain
from tracehound.collect.dedup import canonicalise_url
from tracehound.collect.fetch import FetchResult
from tracehound.collect.records import doc_id
from tracehound.collect.rows import document_row, source_row
from tracehound.config import PrimarySettings, RunConfig, Window

PRIMARY_TYPE = "primary"
PRIMARY_FOUND_BY = "primary"

# extract(fetch_result, window) -> (headline, date as YYYY-MM-DD or None), or None when nothing could be read.
ExtractHook = Callable[[FetchResult, Window], "tuple[str, str | None] | None"]

_TITLE = re.compile(rb"<title\b[^>]*>(.*?)</title\s*>", re.IGNORECASE | re.DOTALL)
_KEY_CHARS = re.compile(r"[^a-z0-9_]")


def default_extract(result: FetchResult, window: Window) -> tuple[str, str | None] | None:  # noqa: ARG001
    """The page's ``<title>`` as the headline and no date; ``None`` when the page has no usable title."""
    if result.body is None:
        return None
    match = _TITLE.search(result.body[:1_000_000])
    if match is None:
        return None
    title = " ".join(html.unescape(match.group(1).decode("utf-8", errors="replace")).split())
    return (title, None) if title else None


def host_of(url_or_host: str) -> str:
    """The lowercased host of a URL (or a bare host) without a leading ``www.``."""
    text = url_or_host.strip()
    try:
        host = urlsplit(text).hostname if "//" in text else text.split("/", 1)[0].split(":", 1)[0]
    except ValueError:
        host = None
    host = (host or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") and "." in host[4:] else host


def _on_domain(host: str, domains: Iterable[str]) -> bool:
    for domain in domains:
        d = host_of(domain)
        if d and (host == d or host.endswith("." + d)):
            return True
    return False


def is_primary_host(host: str, primary_settings: PrimarySettings) -> bool:
    """True when ``host`` is a primary domain by ``autoprofile.is_primary_domain`` (``.gov``, ``.mil``,
    ``.gov.<cc>``, ``ir.``/``investor.``/``investors.`` subdomains, or a ``[primary] domains`` entry or below
    one), or the host of a ``[primary] urls`` entry (Requirements 11.1, 11.3)."""
    host = host_of(host)
    if not host:
        return False
    return is_primary_domain(host, primary_settings.domains) or host in {host_of(u) for u in primary_settings.urls}


def site_key(host: str) -> str:
    """``site_<host>`` with ``www.`` removed and dots (and any other character outside ``[a-z0-9_]``) as underscores."""
    return "site_" + _KEY_CHARS.sub("_", host_of(host))


def primary_source_for(host: str, config: RunConfig) -> dict[str, Any]:
    """The Source row for a primary document's host (Requirements 11.3, 11.4).

    The ``[[cited_sources]]`` entry whose domains hold the host, or a site
    source ``site_<host>`` of kind ``primary``; either way outside the corpus.
    """
    host = host_of(host)
    for cited in config.cited_sources:
        if _on_domain(host, cited.domains):
            return source_row({"key": cited.key, "name": cited.name, "region": cited.region,
                               "kind": cited.kind, "in_corpus": False})
    return source_row({"key": site_key(host), "name": host, "kind": PRIMARY_TYPE, "in_corpus": False})


@dataclass(frozen=True)
class PrimaryDocument:
    """One primary document read during collect, with its graph rows."""

    url: str
    canonical_url: str
    id: str
    status: str                 # ok | unreadable
    reason: str | None
    document: dict[str, Any]    # upsert_documents row
    source: dict[str, Any]      # upsert_sources row
    published: dict[str, Any]   # upsert_published row


def read_primary(url: str, config: RunConfig, fetcher: Any, generation: int, *,
                 extract: ExtractHook = default_extract) -> PrimaryDocument:
    """Fetch one primary URL (kind ``page``) and build its rows (Requirements 11.2, 11.5, 11.6)."""
    canonical = canonicalise_url(url)
    did = doc_id(canonical)
    result = fetcher.fetch(url, kind="page")
    headline: str | None = None
    date: str | None = None
    if result.outcome == "ok":
        read = extract(result, config.window)
        if read is None:
            status, reason = "unreadable", "empty_text"
        else:
            status, reason = "ok", None
            headline, date = read
    else:
        status, reason = "unreadable", result.outcome
    source = primary_source_for(host_of(canonical), config)
    row = document_row(
        id=did, status=status, counted=False, type=PRIMARY_TYPE, reason=reason, url=url, canonical_url=canonical,
        external_ids=[], date=date, headline=headline,
        found_by=PRIMARY_FOUND_BY, access="archived" if result.via_archive else "direct",
        generation=generation, copies=0, copy_sources=[], copy_urls=[])
    return PrimaryDocument(url=url, canonical_url=canonical, id=did, status=status, reason=reason, document=row,
                           source=source, published={"source_key": source["key"], "document_id": did})


def collect_primary(config: RunConfig, fetcher: Any, generation: int, *,
                    extract: ExtractHook = default_extract) -> list[PrimaryDocument]:
    """Every ``[primary] urls`` entry and every ``[[statements]] primary_url`` read once, ordered by document id;
    repeats of a canonical URL are read once (Requirements 11.2, 41.2)."""
    seen: dict[str, PrimaryDocument] = {}
    statement_urls = tuple(s.primary_url for s in config.statements if s.primary_url)
    for url in (*config.primary.urls, *statement_urls):
        canonical = canonicalise_url(url)
        if doc_id(canonical) not in seen:
            doc = read_primary(url, config, fetcher, generation, extract=extract)
            seen[doc.id] = doc
    return [seen[k] for k in sorted(seen)]


__all__ = ["ExtractHook", "PRIMARY_FOUND_BY", "PRIMARY_TYPE", "PrimaryDocument", "collect_primary",
           "default_extract", "host_of", "is_primary_host", "primary_source_for", "read_primary", "site_key"]
