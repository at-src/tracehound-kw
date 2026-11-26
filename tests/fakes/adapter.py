"""The fake adapter: a test-only adapter for domain ``fake`` over in-memory synthetic records.

The core (collection driver, citation core, claims, ranking, export) is built
and tested against this adapter, so no core test depends on news or papers
code (Requirements 5.6, 5.8). It declares its own document types (``note``,
``digest`` and ``primary``), one citation kind (``link``) and its own list of
allowed analyses. It never reads the network: ``discover`` and ``read`` serve
the ``FakeRecord`` values held on the adapter, and the fetcher passed in is
ignored.

It is registered for tests only, through the ``fake_adapter`` fixture in
``tests/conftest.py``; ``pyproject.toml`` has no entry point for it.

Every name and URL in the records is invented and uses the reserved ``.test``
top-level domain.

The record and result types below stand in for the core types that later
parts define (``Candidate``, ``ExtractedDocument``, ``DiscoveryResult``,
``Citation``); ``tracehound.adapters.base`` names those as ``Any`` until then.
Field names follow the design, so core code reads them the same way.
"""

from __future__ import annotations

import datetime
import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tracehound.adapters.base import CitationContext, CitedDocument, DocumentType, Nouns, Unreadable

DOMAIN = "fake"
CITATION_KIND = "link"

# Analyses the fake adapter allows. Tone and language apply to news and posts
# only, so they are left out; event, statements and region are left out so
# core tests also see analyses skipped because the adapter does not allow them.
FAKE_ANALYSES: frozenset[str] = frozenset({"citations", "claims", "resolution", "rank", "timeline", "findings"})

PROFILE_TABLE = "fake"
PROFILE_KEYS = frozenset({"note"})
SETTINGS_KEYS = frozenset({"note"})


def document_id(canonical_url: str) -> str:
    """``d-<sha256(canonical URL)[:16]>``, the design's document id rule."""
    return "d-" + hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class FakeRecord:
    """One synthetic document served by the fake adapter.

    ``date`` is ``YYYY-MM-DD`` or ``None`` for an undated record. ``cites`` holds
    the canonical URLs the record links to. ``unreadable`` is a fetch outcome
    (``"paywall"``, ``"robots"``, ...) for a record that cannot be read, or
    ``None`` when it can.
    """

    source: str                       # profile key that lists it and publishes it
    url: str                          # canonical, e.g. "https://alpha.test/notes/1"
    headline: str
    date: str | None
    text: str = ""
    summary: str = ""
    type: str = "note"                # one of the fake document types
    cites: tuple[str, ...] = ()
    unreadable: str | None = None


@dataclass(frozen=True)
class FakeCandidate:
    source: str
    url: str
    canonical_url: str
    listed_date: datetime.date | None
    listed_title: str | None
    method: str = "fake_listing"
    listing_url: str = ""
    payload_path: Path | None = None
    found_by: str = "listing"
    access: str = "direct"


@dataclass(frozen=True)
class FakeMethodReport:
    method: str
    listings_tried: int
    listings_failed: int
    entries_seen: int
    candidates_added: int
    notes: list[str] = field(default_factory=list)


@dataclass
class FakeDiscovery:
    candidates: list[FakeCandidate]
    skipped_window: int
    skipped_prefilter: int
    skipped_cap: int
    skipped_known: int
    methods: list[FakeMethodReport]


@dataclass(frozen=True)
class FakeDocument:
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
    published_at: str | None
    date: str | None
    date_estimated: bool
    type: str
    found_by: str
    access: str
    text: str
    sentences: tuple[str, ...]
    links: tuple[str, ...]
    references: tuple[str, ...]
    text_status: str


@dataclass(frozen=True)
class FakeSource:
    key: str
    name: str
    kind: str
    in_corpus: bool = True


@dataclass(frozen=True)
class FakeCitation:
    citing: str                       # citing document id
    target_url: str                   # canonical URL of the cited document
    target: str | None                # cited document id when it is in the corpus
    kind: str = CITATION_KIND
    evidence: str = ""                # the link target URL


def _sentences(headline: str, text: str) -> tuple[str, ...]:
    """The headline is sentence 0; the text is split after each full stop."""
    parts = [p.strip() for p in text.replace("\n", " ").split(". ") if p.strip()]
    return (headline, *(p if p.endswith(".") else p + "." for p in parts))


def _date(value: str | None) -> datetime.date | None:
    return datetime.date.fromisoformat(value) if value else None


def digest_rule(doc: Any, kept: Mapping[str, Any]) -> str | None:
    """A ``digest`` with the same headline as a kept ``note`` from the same source collapses into it."""
    if getattr(doc, "type", None) != "digest":
        return None
    for kept_id in sorted(kept):
        other = kept[kept_id]
        if (other.type == "note" and other.source == doc.source
                and other.headline.casefold() == doc.headline.casefold()):
            return kept_id
    return None


class FakeAdapter:
    """Domain ``fake``: documents from in-memory ``FakeRecord`` values, citations from their ``cites``."""

    domain = DOMAIN
    document_types = (
        DocumentType("note", True, "a synthetic note"),
        DocumentType("digest", True, "a synthetic digest that may repeat a note"),
        DocumentType("primary", False, "a synthetic primary document cited by notes"),
    )
    analyses = FAKE_ANALYSES
    citation_kinds = frozenset({CITATION_KIND})
    nouns = Nouns(("note", "notes"), ("desk", "desks"))

    def __init__(self, records: Iterable[FakeRecord] = ()) -> None:
        self.records: list[FakeRecord] = list(records)

    def load(self, records: Iterable[FakeRecord]) -> None:
        """Replace the records the adapter serves."""
        self.records = list(records)

    def _by_url(self) -> dict[str, FakeRecord]:
        return {r.url: r for r in self.records}

    # -- checks ------------------------------------------------------------

    def check_profile(self, raw: Mapping[str, Any], path: Path) -> list[str]:  # noqa: ARG002
        table = raw.get(PROFILE_TABLE, {})
        if not isinstance(table, Mapping):
            return [f"{PROFILE_TABLE}: must be a table"]
        problems = [f"{PROFILE_TABLE}.{key}: not a fake adapter profile field"
                    for key in sorted(set(table) - PROFILE_KEYS)]
        if "note" in table and not isinstance(table["note"], str):
            problems.append(f"{PROFILE_TABLE}.note: must be a string")
        return problems

    def check_settings(self, raw: Mapping[str, Any]) -> list[str]:
        problems = [f"{key}: not a fake adapter setting" for key in sorted(set(raw) - SETTINGS_KEYS)]
        if "note" in raw and not isinstance(raw["note"], str):
            problems.append("note: must be a string")
        return problems

    # -- collection --------------------------------------------------------

    def discover(self, profile: Any, window: Any, subject: Any, settings: Any, relevance: Any,  # noqa: ARG002
                 adapter_settings: Mapping[str, Any], fetcher: Any, known: Any) -> FakeDiscovery:  # noqa: ARG002
        """The profile's records in the window, ordered by (date, url), skipping known documents.

        Undated records are kept as candidates. ``settings.max_pages_per_source``
        caps the candidates when the settings carry it.
        """
        listed = sorted((r for r in self.records if r.source == profile.key),
                        key=lambda r: (r.date or "", r.url))
        known_ids = frozenset(getattr(known, "ids", ()) or ())
        known_urls = frozenset(getattr(known, "canonical_urls", ()) or ())
        cap = getattr(settings, "max_pages_per_source", None)

        candidates: list[FakeCandidate] = []
        skipped_window = skipped_known = skipped_cap = 0
        for record in listed:
            day = _date(record.date)
            if day is not None and not (window.start <= day <= window.end):
                skipped_window += 1
                continue
            if record.url in known_urls or document_id(record.url) in known_ids:
                skipped_known += 1
                continue
            if cap is not None and len(candidates) >= cap:
                skipped_cap += 1
                continue
            candidates.append(FakeCandidate(
                source=profile.key, url=record.url, canonical_url=record.url, listed_date=day,
                listed_title=record.headline, listing_url=f"fake://{profile.key}/listing"))
        report = FakeMethodReport("fake_listing", 1, 0, len(listed), len(candidates))
        return FakeDiscovery(candidates, skipped_window, 0, skipped_cap, skipped_known, [report])

    def read(self, candidate: FakeCandidate, profile: Any, window: Any,  # noqa: ARG002
             fetcher: Any) -> FakeDocument | Unreadable:  # noqa: ARG002
        """The record behind a candidate as a document, or ``Unreadable`` with its reason."""
        record = self._by_url().get(candidate.canonical_url)
        if record is None:
            return Unreadable(candidate, "http_error")
        if record.unreadable is not None:
            return Unreadable(candidate, record.unreadable)
        if not record.text.strip():
            return Unreadable(candidate, "empty_text")
        return FakeDocument(
            id=document_id(record.url), source=record.source, profile=candidate.source, url=record.url,
            canonical_url=record.url, external_ids=(), headline=record.headline, headline_rebuilt=False,
            summary=record.summary, authors=(), venue=None,
            published_at=f"{record.date}T00:00:00Z" if record.date else None, date=record.date,
            date_estimated=False, type=record.type, found_by=candidate.found_by, access=candidate.access,
            text=record.text, sentences=_sentences(record.headline, record.text), links=tuple(record.cites),
            references=(), text_status="full")

    def source_for(self, doc: FakeDocument, profile: Any) -> FakeSource:
        return FakeSource(key=doc.source, name=profile.name, kind=profile.kind)

    def dedup_rules(self) -> Sequence[Any]:
        return [digest_rule]

    # -- citations ---------------------------------------------------------

    def find_citations(self, doc: FakeDocument, ctx: CitationContext) -> list[FakeCitation]:
        """One ``link`` citation per distinct cited URL, resolved against the corpus by canonical URL."""
        return [FakeCitation(citing=doc.id, target_url=url, target=ctx.corpus_by_url.get(url), evidence=url)
                for url in sorted(set(doc.links)) if url != doc.canonical_url]

    def cited_documents(self, citations: Sequence[FakeCitation], fetcher: Any) -> list[CitedDocument]:  # noqa: ARG002
        """Metadata for cited URLs outside the corpus; records of type ``primary`` keep that type."""
        records = self._by_url()
        # Raw citations carry target_url and target; resolved citations from the citation core have no
        # target_url and are left out.
        urls = sorted({c.target_url for c in citations if getattr(c, "target_url", None) and c.target is None})
        out: list[CitedDocument] = []
        for url in urls:
            record = records.get(url)
            kind = record.type if record is not None else "primary"
            out.append(CitedDocument(canonical_url=url, external_ids=(), type=kind, status="reference",
                                     source_hint=urlsplit(url).hostname))
        return out


__all__ = [
    "CITATION_KIND", "DOMAIN", "FAKE_ANALYSES", "FakeAdapter", "FakeCandidate", "FakeCitation", "FakeDiscovery",
    "FakeDocument", "FakeMethodReport", "FakeRecord", "FakeSource", "digest_rule", "document_id",
]
