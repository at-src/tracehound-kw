"""News seed URLs and the upstream walk (Requirements 46.1-46.7, 10.6, 8.4).

Seeds are document URLs given in ``[seeds] urls``, with ``collect --seed`` or,
after recall is measured, as the link-list entries that ``--add-missing``
reads. Each seed is canonicalised against the included profile whose domains
hold its host, and the seeds are merged and sorted, so their order and any
repeats do not change the result.

The walk is breadth-first from every seed. Each canonical URL is requested at
most once per walk, and a walk that continues (the link-list entries after the
configured seeds) shares the same visited set and upstream page count. A seed
that is read is kept whatever relevance and its date say; a seed dated outside
the window is flagged. A seed or upstream page that cannot be read (robots.txt
disallows it, a paywall, an HTTP error and so on) is recorded as missing with
the reason; no links are followed from it and it does not count towards
``max_upstream_pages``.

An upstream page on an included profile's domains is a counted document of
that profile; one on a ``[primary] domains`` host is a primary document; any
other is a reference document (headline and date only). Links are followed
while the depth is below ``follow_depth``: the distinct canonical links of a
document, sorted, at most ``max_links_per_document`` of them. Once
``max_upstream_pages`` upstream pages have been read, every further upstream
page is counted as skipped by the cap and the walk reports that the cap was
reached.
"""

from __future__ import annotations

import dataclasses
import datetime
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

from tracehound.adapters.base import Unreadable
from tracehound.adapters.news import on_domains
from tracehound.collect.dedup import canonicalise_url
from tracehound.collect.primary import host_of, is_primary_host, site_key
from tracehound.collect.records import Candidate, ExtractedDocument
from tracehound.config import PrimarySettings, SeedSettings, Window
from tracehound.profiles import AccessNotes, SourceProfile

SEED = "seed"
UPSTREAM = "upstream"
LINK_LIST = "link_list"
SEEDS_PROFILE_KEY = "seeds"
SITE_KIND = "site"

# Roles of the pages a walk reads.
ROLE_SEED = "seed"            # depth 0
ROLE_UPSTREAM = "upstream"    # depth > 0, on an included profile's domains
ROLE_PRIMARY = "primary"      # depth > 0, on a [primary] domains host
ROLE_REFERENCE = "reference"  # depth > 0, anywhere else: headline and date only

SEEDS_PROFILE = SourceProfile(key=SEEDS_PROFILE_KEY, name="seeds", adapter="news", kind=SITE_KIND, region=None,
                              domains=(), aliases=(), access=AccessNotes("open"), adapter_section={})


@dataclass
class SeedOutcome:
    """What became of one seed and the upstream pages reached from it."""

    url: str
    canonical_url: str
    document_id: str | None
    profile: str
    source: str
    outcome: str                      # kept | missing:<reason>
    found_by: str = SEED              # seed | link_list
    outside_window: bool = False
    upstream_read: int = 0
    upstream_missing: int = 0
    upstream_skipped_cap: int = 0
    missing_pages: list[dict[str, Any]] = field(default_factory=list)   # {url, depth, reason}

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _is_http(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


class SeedWalk:
    """The breadth-first walk from seed URLs; one per collect run, so no URL is requested twice."""

    def __init__(self, seeds: SeedSettings, profiles: Mapping[str, SourceProfile], primary: PrimarySettings,
                 window: Window, fetcher: Any, adapter: Any) -> None:
        self.seeds = seeds
        self.profiles = profiles
        self.primary = primary
        self.window = window
        self.fetcher = fetcher
        self.adapter = adapter
        self.visited: set[str] = set()
        self.read_upstream = 0
        self.cap_reached = False
        self.outcomes: dict[str, SeedOutcome] = {}
        self.pages: list[dict[str, Any]] = []      # one record per page considered, in walk order
        self._page_of: dict[str, dict[str, Any]] = {}

    # -- helpers -----------------------------------------------------------

    def owner(self, url: str) -> str | None:
        """The included profile whose domains hold the URL's host (www. and m. ignored), by key order."""
        for key in sorted(self.profiles):
            if on_domains(url, self.profiles[key].domains):
                return key
        return None

    def canonical(self, url: str) -> str:
        owner = self.owner(url)
        return canonicalise_url(url, self.profiles[owner] if owner is not None else None)

    def seed_outcomes(self) -> list[SeedOutcome]:
        return [self.outcomes[k] for k in sorted(self.outcomes)]

    # -- the walk ------------------------------------------------------------

    def walk(self, urls: Iterable[str], found_by: Mapping[str, str] | None = None) -> list[ExtractedDocument]:
        """Read the seeds and their upstream pages; returns the documents in read order.

        ``found_by`` maps a seed URL (as given or canonical) to how it was
        found (``link_list``); every other seed is found by ``seed``. A seed
        given as both keeps ``seed``.
        """
        found_by = dict(found_by or {})
        raw: dict[str, str] = {}
        how: dict[str, str] = {}
        for url in sorted(set(urls)):
            canonical = self.canonical(url)
            raw.setdefault(canonical, url)
            given = found_by.get(url) or found_by.get(canonical) or SEED
            how[canonical] = SEED if SEED in (given, how.get(canonical)) else given

        docs: list[ExtractedDocument] = []
        queue: deque[tuple[int, str, str]] = deque()
        queued: set[str] = set()
        for canonical in sorted(raw):
            if canonical in self.outcomes:
                continue
            owner = self.owner(canonical)
            host = host_of(canonical)
            self.outcomes[canonical] = SeedOutcome(
                url=raw[canonical], canonical_url=canonical, document_id=None,
                profile=owner or SEEDS_PROFILE_KEY, source=owner or site_key(host), outcome="",
                found_by=how[canonical])
            if canonical in self.visited:
                earlier = self._page_of.get(canonical, {})
                self.outcomes[canonical].document_id = earlier.get("document_id")
                self.outcomes[canonical].outcome = (earlier.get("outcome") if earlier.get("document_id") is None
                                                    else "kept") or "missing:visited"
                continue
            queue.append((0, canonical, canonical))
            queued.add(canonical)

        while queue:
            depth, url, seed = queue.popleft()
            outcome = self.outcomes[seed]
            owner = self.owner(url)
            host = host_of(url)
            page = {"url": url, "canonical_url": url, "depth": depth, "seed": seed, "owner": owner,
                    "source": owner or site_key(host), "found_by": how[seed] if depth == 0 else UPSTREAM,
                    "role": None, "outcome": None, "document_id": None, "access": "direct"}
            self.pages.append(page)
            self._page_of[url] = page
            self.visited.add(url)
            if depth > 0 and self.read_upstream >= self.seeds.max_upstream_pages:
                outcome.upstream_skipped_cap += 1
                self.cap_reached = True
                page["outcome"] = "skipped_cap"
                continue
            profile = self.profiles[owner] if owner is not None else SEEDS_PROFILE
            candidate = Candidate(source=page["source"], url=url, canonical_url=url, listed_date=None,
                                  listed_title=None, method=SEED if depth == 0 else UPSTREAM, listing_url=None,
                                  payload_path=None, found_by=page["found_by"])
            result = self.adapter.read(candidate, profile, self.window, self.fetcher)
            if isinstance(result, Unreadable):
                reason = str(result.reason)
                page["outcome"] = f"missing:{reason}"
                if depth == 0:
                    outcome.outcome = f"missing:{reason}"
                else:
                    outcome.upstream_missing += 1
                    outcome.missing_pages.append({"url": url, "depth": depth, "reason": reason})
                continue

            doc = self._classify(result, depth, owner, host, page["found_by"])
            page["role"] = (ROLE_SEED if depth == 0 else ROLE_UPSTREAM if owner is not None
                            else ROLE_PRIMARY if doc.type == ROLE_PRIMARY else ROLE_REFERENCE)
            page["outcome"] = "read"
            page["document_id"] = doc.id
            page["access"] = doc.access
            self.visited.add(doc.canonical_url)
            docs.append(doc)
            if depth == 0:
                outcome.outcome = "kept"
                outcome.document_id = doc.id
                day = _day(doc.date)
                outcome.outside_window = day is not None and not self.window.contains(day)
            else:
                outcome.upstream_read += 1
                self.read_upstream += 1

            if depth < self.seeds.follow_depth:
                for link in self._links(doc):
                    if link not in self.visited and link not in queued:
                        queued.add(link)
                        queue.append((depth + 1, link, seed))
        return docs

    def _classify(self, doc: ExtractedDocument, depth: int, owner: str | None, host: str,
                  found_by: str) -> ExtractedDocument:
        if owner is not None:
            return dataclasses.replace(doc, source=owner, profile=owner, found_by=found_by)
        changes: dict[str, Any] = {"source": site_key(host), "profile": SEEDS_PROFILE_KEY, "found_by": found_by}
        if depth > 0 and is_primary_host(host, self.primary):
            changes["type"] = ROLE_PRIMARY
        return dataclasses.replace(doc, **changes)

    def _links(self, doc: ExtractedDocument) -> list[str]:
        out: set[str] = set()
        for link in doc.links:
            href = urljoin(doc.url, link.href)
            if _is_http(href):
                canonical = self.canonical(href)
                if canonical != doc.canonical_url:
                    out.add(canonical)
        return sorted(out)[: self.seeds.max_links_per_document]


def _day(text: Any) -> datetime.date | None:
    if not text:
        return None
    try:
        return datetime.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def read_seeds(seeds: SeedSettings, profiles: Mapping[str, SourceProfile], primary: PrimarySettings,
               window: Window, fetcher: Any, adapter: Any, *, extra_urls: Sequence[str] = (),
               extra_found_by: Mapping[str, str] | None = None
               ) -> tuple[list[ExtractedDocument], list[SeedOutcome], bool]:
    """Read ``seeds.urls`` and ``extra_urls`` and walk upstream from them (Requirements 46.1-46.7, 10.6, 8.4).

    Returns the documents in read order, one outcome per seed sorted by
    canonical URL, and whether ``max_upstream_pages`` was reached.
    """
    walk = SeedWalk(seeds, profiles, primary, window, fetcher, adapter)
    docs = walk.walk([*seeds.urls, *extra_urls], extra_found_by)
    return docs, walk.seed_outcomes(), walk.cap_reached


class NewsSeedReader:
    """The ``seed_reader`` hook for ``collect``: the configured seeds, then the link-list entries to add.

    Both calls share one ``SeedWalk``, so a URL read for a seed is not
    requested again for a link-list entry or an upstream page.
    """

    def __init__(self, urls: Sequence[str], adapter: Any) -> None:
        self.urls = tuple(urls)
        self.adapter = adapter
        self.walk: SeedWalk | None = None

    def __call__(self, *, config: Any, fetcher: Any, profiles: Mapping[str, SourceProfile], known: Any = None,
                 generation: int = 0, link_list_urls: Sequence[str] | None = None
                 ) -> tuple[list[ExtractedDocument], list[dict[str, Any]], bool]:
        del known, generation
        included = {k: profiles[k] for k in config.sources.include if k in profiles}
        if self.walk is None:
            seeds = dataclasses.replace(config.seeds, urls=self.urls)
            self.walk = SeedWalk(seeds, included, config.primary, config.window, fetcher, self.adapter)
        start = len(self.walk.pages)
        if link_list_urls is None:
            docs = self.walk.walk(self.urls)
        else:
            docs = self.walk.walk(link_list_urls, dict.fromkeys(link_list_urls, LINK_LIST))
        return docs, [dict(p) for p in self.walk.pages[start:]], self.walk.cap_reached

    def outcomes(self) -> list[SeedOutcome]:
        return self.walk.seed_outcomes() if self.walk is not None else []

    @property
    def cap_reached(self) -> bool:
        return self.walk is not None and self.walk.cap_reached


__all__ = ["NewsSeedReader", "SEEDS_PROFILE", "SeedOutcome", "SeedWalk", "read_seeds"]
