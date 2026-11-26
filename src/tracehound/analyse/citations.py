"""The citation core: resolves the citations an adapter finds into CITES edges (Requirements 4.3, 4.8, 9.11,
13.3, 17.1-17.10).

An adapter's ``find_citations`` returns raw citations: links and references
carry the cited URL (``href``) or an external id, credits carry the cited
source key. This module resolves each raw citation without a model, in this
order:

- a credit (``credit`` or ``first_credit``) is an edge from the document to
  the credited Source (resolution ``name``); a credit of the document's own
  source, or of a source neither the matcher nor the graph knows, is dropped,
  and a credited source the matcher knows gets a Source row outside the corpus
  (kind ``named`` when its entry has none);
- a link or reference whose URL or external id belongs to a document in the
  graph (kept documents and their collapsed copies) is an edge to that
  Document (resolution ``url`` or ``external_id``, after what matched); a
  citation of the document itself is dropped. A URL is canonicalised with
  the profile that owns its host, as collection does;
- a URL on a ``[primary] domains`` host is an edge to a primary Document,
  created outside the corpus as a reference when it is not in the graph yet
  (resolution ``url``);
- a URL on a domain of a source profile, a ``[[cited_sources]]`` entry or a
  name the adapter ships is an edge to that Source (resolution ``domain``);
- any other URL is an edge to a site Source ``site_<host>`` outside the
  corpus (resolution ``host``).

A link to the document's own source by domain or host is dropped. There is
one edge per (citing document, target, kind): repeats add to ``count`` and
their sentence indexes are merged; the first evidence is kept. ``later`` is
true when the cited document is dated after the citing one.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

from tracehound.adapters.base import PRIMARY_TYPE, CitationContext, CitedDocument
from tracehound.collect.dedup import canonicalise_owned
from tracehound.collect.primary import is_primary_host, site_key
from tracehound.collect.records import doc_id

CREDIT_KINDS = frozenset({"credit", "first_credit"})
LINK_KINDS = frozenset({"link", "reference"})
SITE_KIND = "site"
NAMED_KIND = "named"
CITATION_FOUND_BY = "citation"


@dataclass(frozen=True)
class Citation:
    """One citation from a document to a Document or a Source.

    Raw citations from an adapter also carry ``href`` (the cited URL, canonical
    where known), ``external_id`` and ``sentence_index``; resolved citations
    keep ``href`` and ``external_id`` for the record.
    """

    from_id: str
    to_document: str | None
    to_source: str | None
    kind: str                     # link | credit | first_credit | reference
    resolution: str               # url | domain | host | name | external_id | claim_date
    evidence: str
    sentence_indexes: tuple[int, ...] = ()
    count: int = 1
    later: bool = False
    href: str | None = None
    external_id: str | None = None
    sentence_index: int | None = None

    def as_row(self) -> dict[str, Any]:
        return {"from_id": self.from_id, "to_document": self.to_document, "to_source": self.to_source,
                "kind": self.kind, "resolution": self.resolution, "evidence": self.evidence,
                "sentence_indexes": list(self.sentence_indexes), "count": self.count, "later": self.later,
                "href": self.href, "external_id": self.external_id}


@dataclass(frozen=True)
class NamedSource:
    """A source the matcher knows by name and by domain."""

    key: str
    name: str
    aliases: tuple[str, ...]
    domains: tuple[str, ...]
    kind: str | None
    region: str | None

    def row(self) -> dict[str, Any]:
        """A Source row outside the corpus; stored values are never overwritten by it."""
        return {"key": self.key, "name": self.name, "region": self.region, "kind": self.kind, "in_corpus": False,
                "access_status": None, "access_note": None}


def bare_host(url_or_host: str) -> str:
    """The lowercased host of a URL (or a bare host) without a leading ``www.`` or ``m.``."""
    text = url_or_host.strip()
    try:
        host = urlsplit(text).hostname if "//" in text else text.split("/", 1)[0].split(":", 1)[0]
    except ValueError:
        host = None
    host = (host or "").lower().rstrip(".")
    for prefix in ("www.", "m."):
        if host.startswith(prefix) and "." in host[len(prefix):]:
            host = host[len(prefix):]
    return host


def _on(host: str, domain: str) -> bool:
    d = bare_host(domain)
    return bool(d) and (host == d or host.endswith("." + d))


class SourceNameMatcher:
    """Finds source names and aliases in a sentence, and sources by host.

    Names come from source profiles (by key), then ``[[cited_sources]]``, then
    the names an adapter ships; a key or a name already taken by an earlier
    entry is not taken again. Matching is case-insensitive and word-bounded;
    the longest name wins and matches do not overlap.
    """

    def __init__(self, profiles: Mapping[str, Any], cited: Sequence[Any], shipped: Sequence[Any] = ()) -> None:
        self.sources: dict[str, NamedSource] = {}
        for key in sorted(profiles):
            p = profiles[key]
            self._add(NamedSource(p.key, p.name, tuple(p.aliases), tuple(p.domains), p.kind, p.region))
        for entry in (*cited, *shipped):
            self._add(NamedSource(entry.key, entry.name, tuple(entry.aliases), tuple(entry.domains), entry.kind,
                                  getattr(entry, "region", None)))
        self._names: dict[str, str] = {}
        for source in self.sources.values():
            for name in (source.name, *source.aliases):
                folded = " ".join(name.split()).casefold()
                if folded:
                    self._names.setdefault(folded, source.key)
        variants = sorted(self._names, key=lambda n: (-len(n), n))
        self._pattern = (re.compile(r"(?<!\w)(?:" + "|".join(r"\s+".join(re.escape(w) for w in v.split())
                                                             for v in variants) + r")(?!\w)", re.IGNORECASE)
                         if variants else None)

    def _add(self, source: NamedSource) -> None:
        if source.key and source.key not in self.sources:
            self.sources[source.key] = source

    def find(self, sentence: str) -> list[tuple[str, int, int]]:
        """``(source key, start, end)`` for each name found, left to right."""
        if self._pattern is None or not sentence:
            return []
        out = []
        for match in self._pattern.finditer(sentence):
            key = self._names.get(" ".join(match.group(0).split()).casefold())
            if key is not None:
                out.append((key, match.start(), match.end()))
        return out

    def source_for_host(self, host: str) -> str | None:
        """The key of the source whose domain holds ``host`` (the longest domain wins), or ``None``."""
        best: tuple[int, str] | None = None
        for key in sorted(self.sources):
            for domain in self.sources[key].domains:
                if _on(host, domain):
                    length = len(bare_host(domain))
                    if best is None or length > best[0]:
                        best = (length, key)
        return best[1] if best is not None else None


@dataclass
class CitationBatch:
    """Resolved citations, the Source rows they cite, and the cited documents outside the corpus."""

    citations: list[Citation] = field(default_factory=list)
    new_sources: list[dict[str, Any]] = field(default_factory=list)
    cited_documents: list[CitedDocument] = field(default_factory=list)


def site_source_row(host: str) -> dict[str, Any]:
    """The Source row ``site_<host>`` outside the corpus for a cited host."""
    return {"key": site_key(host), "name": host, "region": None, "kind": SITE_KIND, "in_corpus": False,
            "access_status": None, "access_note": None}


def primary_source_row(host: str, ctx: CitationContext) -> dict[str, Any]:
    """The Source of a primary document: the ``[[cited_sources]]`` entry whose domains hold the host, otherwise
    ``site_<host>`` of kind ``primary``; outside the corpus either way."""
    for cited in ctx.cited_sources:
        if any(_on(host, d) for d in cited.domains):
            return {"key": cited.key, "name": cited.name, "region": getattr(cited, "region", None),
                    "kind": cited.kind, "in_corpus": False, "access_status": None, "access_note": None}
    return site_source_row(host) | {"kind": PRIMARY_TYPE}


def _raw_fields(raw: Any) -> tuple[str, str | None, str | None, str | None, str, tuple[int, ...]]:
    """kind, href, external_id, to_source, evidence and sentence indexes of an adapter's raw citation."""
    kind = str(getattr(raw, "kind", "link"))
    href = getattr(raw, "href", None) or getattr(raw, "target_url", None)
    indexes = set(getattr(raw, "sentence_indexes", ()) or ())
    index = getattr(raw, "sentence_index", None)
    if index is not None:
        indexes.add(int(index))
    return (kind, href, getattr(raw, "external_id", None), getattr(raw, "to_source", None),
            str(getattr(raw, "evidence", "") or ""), tuple(sorted(indexes)))


def find_all_citations(docs: Iterable[Any], adapter: Any, ctx: CitationContext, *,
                       target_dates: Mapping[str, str | None] | None = None, fetcher: Any = None,
                       known_sources: Collection[str] = ()) -> CitationBatch:
    """Resolve every citation the adapter finds in ``docs``; see the module docstring.

    ``target_dates`` maps document ids in the graph to their dates, for the
    ``later`` flag; the citing documents' own dates are used as well.
    ``known_sources`` holds the Source keys already in the graph: a credit of a
    source neither the matcher nor the graph knows is dropped. The result is
    the same for the same documents and context, in a fixed order.
    """
    docs = sorted(docs, key=lambda d: d.id)
    dates: dict[str, str | None] = dict(target_dates or {})
    dates.update({d.id: d.date for d in docs})
    matcher = ctx.matcher
    stored_sources = set(known_sources)
    batch = CitationBatch()
    sources: dict[str, dict[str, Any]] = {}
    primary_docs: dict[str, CitedDocument] = {}

    for doc in docs:
        merged: dict[tuple[str, str, str], Citation] = {}
        for raw in adapter.find_citations(doc, ctx):
            kind, href, external_id, to_source, evidence, indexes = _raw_fields(raw)
            to_document: str | None = None
            if kind in CREDIT_KINDS:
                if not to_source or to_source == doc.source:
                    continue
                resolution = "name"
                named = matcher.sources.get(to_source) if matcher is not None else None
                if named is not None:
                    row = named.row()
                    sources.setdefault(to_source, row | {"kind": row["kind"] or NAMED_KIND})
                elif to_source not in stored_sources:
                    continue
            else:
                to_source = None
                target, resolution = None, "url"
                if href:
                    target = ctx.corpus_by_url.get(href)
                if target is None and external_id:
                    target = ctx.corpus_by_external_id.get(external_id)
                    resolution = "external_id" if target is not None else "url"
                canonical = canonicalise_owned(href, ctx.profiles) if href else None
                if target is None and canonical is not None:
                    target, resolution = ctx.corpus_by_url.get(canonical), "url"
                if target is not None:
                    if target == doc.id:
                        continue
                    to_document = target
                elif canonical is None:
                    continue
                else:
                    host = bare_host(canonical)
                    if not host:
                        continue
                    if ctx.primary is not None and is_primary_host(host, ctx.primary):
                        to_document, resolution = doc_id(canonical), "url"
                        if to_document == doc.id:
                            continue
                        if to_document not in primary_docs:
                            primary_docs[to_document] = CitedDocument(
                                canonical_url=canonical, external_ids=(), type=PRIMARY_TYPE, status="reference",
                                source_hint=host)
                    else:
                        key = matcher.source_for_host(host) if matcher is not None else None
                        if key is not None:
                            resolution, to_source = "domain", key
                            row = matcher.sources[key].row()
                        else:
                            row = site_source_row(host)
                            resolution, to_source = "host", row["key"]
                        if to_source == doc.source:
                            continue
                        sources.setdefault(to_source, row)
            later = bool(to_document and doc.date and dates.get(to_document)
                         and str(dates[to_document]) > str(doc.date))
            ident = (to_document or "", to_source or "", kind)
            found = merged.get(ident)
            if found is None:
                merged[ident] = Citation(from_id=doc.id, to_document=to_document, to_source=to_source, kind=kind,
                                         resolution=resolution, evidence=evidence, sentence_indexes=indexes,
                                         later=later, href=href, external_id=external_id)
            else:
                merged[ident] = replace(found, count=found.count + 1,
                                        sentence_indexes=tuple(sorted({*found.sentence_indexes, *indexes})))
        batch.citations.extend(merged[k] for k in sorted(merged))

    batch.new_sources = [sources[k] for k in sorted(sources)]
    batch.cited_documents = [primary_docs[k] for k in sorted(primary_docs)]
    known = {doc_id(c.canonical_url) for c in batch.cited_documents}
    for cited in adapter.cited_documents(batch.citations, fetcher) or ():
        if doc_id(cited.canonical_url) not in known:
            known.add(doc_id(cited.canonical_url))
            batch.cited_documents.append(cited)
    return batch


__all__ = ["CITATION_FOUND_BY", "CREDIT_KINDS", "LINK_KINDS", "Citation", "CitationBatch", "NamedSource",
           "SourceNameMatcher", "bare_host", "find_all_citations", "primary_source_row", "site_source_row"]
