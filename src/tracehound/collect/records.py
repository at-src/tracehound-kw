"""Shared collection records: listing entries, candidates, discovery results and extracted documents.

Plain dataclasses passed between discovery, fetching, extraction, copy collapse
and relevance filtering (Requirements 9.1-9.10, 10.1-10.3, 10.6).
"""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class ListingEntry:
    """One entry read from a listing (sitemap, feed, topic or archive page)."""

    url: str
    date: datetime.date | None
    title: str | None
    listing_url: str
    new_listing_fetches: int = 0


@dataclass(frozen=True)
class Candidate:
    """A document URL chosen for fetching."""

    source: str
    url: str
    canonical_url: str
    listed_date: datetime.date | None
    listed_title: str | None
    method: str
    listing_url: str | None
    payload_path: Path | None
    found_by: str            # listing | search | seed | upstream | link_list | citation
    access: str = "direct"


@dataclass
class MethodReport:
    """What one discovery method did for one source."""

    method: str
    listings_tried: int = 0
    listings_failed: int = 0
    entries_seen: int = 0
    candidates_added: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass
class DiscoveryResult:
    """The candidates found for one source and the counts of entries left out."""

    candidates: list[Candidate] = field(default_factory=list)
    skipped_window: int = 0
    skipped_prefilter: int = 0
    skipped_cap: int = 0
    skipped_known: int = 0
    methods: list[MethodReport] = field(default_factory=list)


@dataclass(frozen=True)
class Link:
    href: str
    anchor_text: str
    sentence_index: int | None


@dataclass(frozen=True)
class Reference:
    external_id: str | None
    canonical_url: str | None


@dataclass(frozen=True)
class ExtractedDocument:
    """A fetched document after extraction."""

    id: str
    source: str
    profile: str
    url: str
    canonical_url: str
    external_ids: tuple[str, ...]
    headline: str
    headline_rebuilt: bool
    summary: str
    authors: tuple[str, ...]
    venue: str | None
    published_at: str | None     # ISO 8601, UTC
    date: str | None             # YYYY-MM-DD
    date_estimated: bool
    type: str
    found_by: str
    access: str
    text: str
    sentences: tuple[str, ...]
    links: tuple[Link, ...]
    references: tuple[Reference, ...]
    text_status: str             # full | partial

    def with_found_by(self, value: str) -> ExtractedDocument:
        return dataclasses.replace(self, found_by=value)


def doc_id(canonical_identifier: str) -> str:
    """The document id for a canonical URL or external id: ``d-`` and 16 hex digits of its SHA-256."""
    return "d-" + hashlib.sha256(canonical_identifier.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class KnownDocuments:
    """Documents already in the run's graph, used to skip or retry candidates."""

    ids: frozenset[str] = frozenset()
    canonical_urls: frozenset[str] = frozenset()
    external_ids: frozenset[str] = frozenset()
    retry_ids: frozenset[str] = frozenset()
    found_by_url: Mapping[str, str] = field(default_factory=dict)
