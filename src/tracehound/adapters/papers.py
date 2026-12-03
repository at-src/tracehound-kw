"""The papers adapter: scholarly works from OpenAlex, traced through their reference lists (Requirements 34.1-34.16,
10.6, 14.1, 14.5, 37.2, 37.3).

Domain ``papers``: an author (or institution) publishes papers; papers cite
papers through their reference lists. Every request goes through the shared
fetcher to the profile's own API host, with tracehound's honest user agent and
no key, token or email address.

Discovery, for the one ``openalex`` profile:

1. **Seeds** (``seeds = ["doi:...", "openalex:W...", "arxiv:..."]``) are looked
   up one record at a time (free single-record lookups); an arXiv id is looked
   up by its arXiv DOI, ``10.48550/arXiv.<id>``.
2. **Search** (``search = true``) searches titles and abstracts for the subject
   name and aliases within the window, with the profile's filters, up to
   ``max_results`` works by basic paging (never past the 10,000-result limit;
   the rest is ``skipped_cap``).
3. **References** (``follow_references = n``, default 1): the works that the
   papers found so far cite, at most ``max_references`` per paper, are read in
   batches of up to 100 ids, for ``n`` hops upstream.
4. **Citing papers** (``follow_citations = n``, default 1): the works that cite
   each seed or search result, at most ``max_citing`` per paper, for ``n`` hops
   downstream.

Which references and citing papers are kept is set by ``rank``:
``"cited_by"`` keeps the most cited; ``"cocitation"`` (default) ranks them by
their links to the seed and search records (direct citation, shared
references, and works citing both, from at most ``max_rank_queries`` count
requests per collection, default 200), with citing papers drawn from a pool
of up to three times ``max_citing``. See :func:`rank_candidates`.

Every listing response holds full work records; each is cached as
``<cache>/openalex/<id>.json`` and handed on in ``Candidate.payload_path``, so
reading needs no further request. Papers outside the window are skipped and
counted, and papers already in the graph are skipped for ``update``. Seeds and
papers reached by references or citations are exempt from relevance
(``found_by`` ``seed`` or ``citation``).

Reading rebuilds the abstract from OpenAlex's inverted index; a work without
an abstract is read in part and still traced through its references. Each
reference becomes a ``reference`` citation resolved by external id. A
reference to a work that was not collected is not written: the graph holds
the papers collected and the references among them.

In the ``cite`` stage, with ``citation_purpose = true`` (default) and the
``semanticscholar`` helper profile in the profiles folder, each paper's
references are also read from Semantic Scholar's API (by DOI, else arXiv id)
and matched to its reference citations by external id; each match gets its
purpose (``background``, ``methodology``, ``result``), influence flag and up
to three citation contexts of at most 300 characters. The user's key, when
the profile's ``key_env`` variable is set, goes only in the ``x-api-key``
header. See :meth:`PapersAdapter.citation_details`.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
import urllib.parse
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tracehound.adapters.base import (ApiLimits, CitationContext, CitationDetail, CitedDocument, DocumentType, Nouns,
                                      Unreadable, api_limits, check_api_limits)
from tracehound.analyse.citations import Citation
from tracehound.analyse.sentences import split_sentences
from tracehound.collect.records import Candidate, DiscoveryResult, ExtractedDocument, MethodReport, Reference, doc_id

if TYPE_CHECKING:
    from tracehound.collect.fetch import Fetcher
    from tracehound.collect.records import KnownDocuments
    from tracehound.config import CollectSettings, RelevanceSettings, Subject, Window
    from tracehound.profiles import SourceProfile

DOMAIN = "papers"
WORK_URL = "https://openalex.org/"
PAYLOAD_DIR = "openalex"
MAX_IDS_PER_CALL = 100
RESULT_LIMIT = 10_000
SELECT = ("id,doi,title,display_name,publication_date,publication_year,type,authorships,referenced_works,"
          "abstract_inverted_index,primary_location,primary_topic,cited_by_count")
DOCUMENT_TYPES = (
    DocumentType("paper", True, "journal or conference paper"),
    DocumentType("preprint", True, "preprint"),
    DocumentType("review", True, "review article"),
    DocumentType("primary", False, "dataset or other primary document"),
)
TYPE_MAP = {"preprint": "preprint", "review": "review", "dataset": "primary"}
SOURCE_BY = ("first_author", "last_author", "first_institution")
RANKS = ("cocitation", "cited_by")
CITING_POOL = 3
SETTINGS_KEYS = frozenset({"seeds", "search", "follow_citations", "follow_references", "source_by", "max_results",
                           "max_citing", "max_references", "same_field", "rank", "max_rank_queries",
                           "citation_purpose", *ApiLimits.LIMIT_KEYS})
DEFAULTS: dict[str, Any] = {"seeds": [], "search": False, "follow_citations": 1, "follow_references": 1,
                            "source_by": "first_author", "max_results": 25, "max_citing": 15, "max_references": 15,
                            "same_field": True, "rank": "cocitation", "max_rank_queries": 200,
                            "citation_purpose": True}
PURPOSE_PROFILE = "semanticscholar"
PURPOSE_BASE = "https://api.semanticscholar.org/graph/v1"
PURPOSE_KEY_ENV = "SEMANTIC_SCHOLAR_API_KEY"
PURPOSE_FIELDS = "contexts,intents,isInfluential,externalIds"
PURPOSES = frozenset({"background", "methodology", "result"})
MAX_CONTEXTS = 3
MAX_CONTEXT_CHARS = 300
PROFILE_TABLES = frozenset({"api", "filters"})
_SEED = re.compile(r"^(doi:10\.\d{4,9}/\S+|openalex:W\d+|arxiv:\d{4}\.\d{4,5}(v\d+)?)$", re.IGNORECASE)
_FILTER_IDS = {"venues": re.compile(r"^S\d+$"), "institutions": re.compile(r"^I\d+$")}
_WORK_TYPES = frozenset({"article", "conference-paper", "preprint", "review", "dataset", "book-chapter", "book", "dissertation",
                         "report", "other"})
_WORK_ID = re.compile(r"^W\d{1,12}$")
_CREDENTIAL = re.compile(r"key|token|secret|password|mailto|email", re.IGNORECASE)
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def short_id(value: str | None) -> str:
    """``W123`` from ``https://openalex.org/W123`` (also for author and institution ids)."""
    return str(value or "").rstrip("/").rsplit("/", 1)[-1]


def rebuild_abstract(index: Mapping[str, Sequence[int]] | None) -> str:
    """The abstract text from OpenAlex's inverted index: each word at each of its positions, in order."""
    if not isinstance(index, Mapping):
        return ""
    placed: dict[int, str] = {}
    for word, positions in index.items():
        if isinstance(positions, list):
            for p in positions:
                if isinstance(p, int) and p >= 0:
                    placed[p] = str(word)
    return " ".join(placed[p] for p in sorted(placed))


def _doi(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
    return text.lower() or None


def _date(record: Mapping[str, Any]) -> tuple[datetime.date | None, bool]:
    value = record.get("publication_date")
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value[:10]), False
        except ValueError:
            pass
    year = record.get("publication_year")
    if isinstance(year, int) and 1000 <= year <= 9999:
        return datetime.date(year, 1, 1), True
    return None, False


def field_of(record: Mapping[str, Any]) -> str | None:
    """The OpenAlex field (for example Computer Science) of a work's primary topic, or ``None``."""
    topic = record.get("primary_topic")
    field = topic.get("field") if isinstance(topic, Mapping) else None
    return str(field.get("id")) if isinstance(field, Mapping) and field.get("id") else None


def related(record: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """False only when both works have a primary-topic field and the fields differ."""
    a, b = field_of(record), field_of(other)
    return a is None or b is None or a == b


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def settings_of(raw: Mapping[str, Any]) -> dict[str, Any]:
    return DEFAULTS | {k: v for k, v in raw.items() if k in SETTINGS_KEYS}


def _refs(record: Mapping[str, Any]) -> set[str]:
    return {short_id(r) for r in record.get("referenced_works") or [] if isinstance(r, str)}


def recency_weight(publication_year: Any, window_end_year: int) -> float:
    """``1 + ln(1 + 4 / t)`` with ``t = max(1, window_end_year - publication_year)``; a work without a year
    counts as published in the window's end year."""
    year = publication_year if isinstance(publication_year, int) and not isinstance(publication_year, bool) \
        else window_end_year
    t = max(1, window_end_year - year)
    return 1.0 + math.log(1.0 + 4.0 / t)


def rank_candidates(candidates: Sequence[Mapping[str, Any]], roots: Sequence[Mapping[str, Any]], *, kind: str,
                    rank: str, cocited: Mapping[str, int] | None = None,
                    window_end_year: int) -> list[Mapping[str, Any]]:
    """The candidates in rank order, each once (Requirements 9.1-9.3).

    ``rank = "cited_by"`` sorts by ``(-cited_by_count, work id)``. ``rank = "cocitation"`` scores each candidate
    against the roots (seed and search records) and sorts by ``(-score, -cited_by_count, work id)``:

    - ``kind = "references"``: ``cited + coupling + cocited``, where ``cited`` is the number of roots whose
      reference lists hold the candidate;
    - ``kind = "citing"``: ``citing + coupling + cocited * w``, where ``citing`` is the number of roots in the
      candidate's reference list and ``w`` is :func:`recency_weight`.

    ``coupling`` is the number of the candidate's references that are also references of a root, and ``cocited``
    (from ``cocited``, by short work id, 0 when absent) the number of works citing both the candidate and a root,
    summed over the roots.
    """
    def ident(record: Mapping[str, Any]) -> str:
        return short_id(record.get("id"))

    if rank != "cocitation":
        return sorted(candidates, key=lambda r: (-_count(r.get("cited_by_count")), ident(r)))
    root_ids = [ident(r) for r in roots]
    root_refs = [_refs(r) for r in roots]
    shared = set().union(*root_refs)
    counts = cocited or {}

    def score(record: Mapping[str, Any]) -> float:
        work, refs = ident(record), _refs(record)
        coupling = len(refs & shared)
        together = _count(counts.get(work, 0))
        if kind == "citing":
            direct = sum(1 for root in root_ids if root in refs)
            return direct + coupling + together * recency_weight(record.get("publication_year"), window_end_year)
        direct = sum(1 for refs_of_root in root_refs if work in refs_of_root)
        return float(direct + coupling + together)

    return sorted(candidates, key=lambda r: (-score(r), -_count(r.get("cited_by_count")), ident(r)))


# ---------------------------------------------------------------------------
# The OpenAlex client
# ---------------------------------------------------------------------------


class Budget(Exception):
    """OpenAlex answered that the request budget is used up, or another request failed."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class OpenAlexClient:
    """Requests to the profile's OpenAlex API through the shared fetcher."""

    def __init__(self, profile: SourceProfile, fetcher: Fetcher, limits: ApiLimits | None = None) -> None:
        api = profile.adapter_section.get("api", {}) or {}
        self.base = str(api.get("base_url", "https://api.openalex.org")).rstrip("/")
        self.per_page = int(api.get("per_page", 100))
        self.limit = min(int(api.get("max_results_per_query", RESULT_LIMIT)), RESULT_LIMIT)
        self.limits = limits or api_limits(profile, {})
        self.interval = self.limits.min_interval_seconds
        self.fetcher = fetcher
        self.requests = 0

    def _get(self, path: str, params: Mapping[str, Any]) -> Any:
        url = f"{self.base}{path}?{urllib.parse.urlencode(dict(params), safe=':|,')}"
        if self.limits.max_per_run is not None and self.requests >= self.limits.max_per_run:
            raise Budget("budget")
        result = self.fetcher.fetch(url, kind="api", host_interval=self.interval)
        self.requests += 1
        if result.outcome == "budget" or result.status == 429:
            raise Budget("budget")
        if result.outcome != "ok" or result.body is None:
            raise Budget(result.outcome if result.outcome != "ok" else "unreadable")
        try:
            return json.loads(result.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise Budget("unreadable") from None

    def work(self, ident: str) -> dict[str, Any] | None:
        """One work by ``doi:``, ``openalex:`` or ``arxiv:`` id; ``None`` when OpenAlex has no such work."""
        scheme, _, value = ident.partition(":")
        scheme = scheme.lower()
        path = {"openalex": f"/works/{value}", "doi": f"/works/doi:{value}",
                "arxiv": f"/works/doi:10.48550/arXiv.{value}"}[scheme]
        try:
            data = self._get(path, {"select": SELECT})
        except Budget as exc:
            if exc.reason in ("http_error", "unreadable"):
                return None
            raise
        return data if isinstance(data, dict) and data.get("id") else None

    def _results(self, data: Any) -> tuple[list[dict[str, Any]], int]:
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise Budget("unreadable")
        count = data.get("meta", {}).get("count") if isinstance(data.get("meta"), dict) else None
        rows = [r for r in data["results"] if isinstance(r, dict) and r.get("id")]
        return rows, int(count) if isinstance(count, int) else len(rows)

    def works(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        """Works by OpenAlex id, up to 100 per request."""
        out: list[dict[str, Any]] = []
        for start in range(0, len(ids), MAX_IDS_PER_CALL):
            chunk = ids[start:start + MAX_IDS_PER_CALL]
            data = self._get("/works", {"filter": "openalex_id:" + "|".join(chunk), "per_page": MAX_IDS_PER_CALL,
                                        "select": SELECT})
            out.extend(self._results(data)[0])
        return out

    def listing(self, params: Mapping[str, Any], want: int) -> tuple[list[dict[str, Any]], int]:
        """Up to ``want`` works of one query by basic paging; returns them and the count left out by the caps."""
        want = min(want, self.limit)
        rows: list[dict[str, Any]] = []
        page, total = 1, 0
        while len(rows) < want:
            per_page = max(1, min(self.per_page, want - len(rows)))
            data = self._get("/works", dict(params) | {"per_page": per_page, "page": page, "select": SELECT})
            found, total = self._results(data)
            rows.extend(found)
            if len(found) < per_page or page * per_page >= min(total, self.limit):
                break
            page += 1
        return rows[:want], max(0, total - len(rows[:want]))

    @staticmethod
    def window_filter(window: Window) -> str:
        return f"from_publication_date:{window.start.isoformat()},to_publication_date:{window.end.isoformat()}"

    def search(self, terms: Sequence[str], window: Window, filters: str, want: int) -> tuple[list[dict], int]:
        query = " OR ".join(f'"{t}"' for t in terms if t)
        return self.listing({"search": query, "filter": self.window_filter(window) + filters}, want)

    def citing(self, work_id: str, window: Window, filters: str, want: int) -> tuple[list[dict], int]:
        return self.listing({"filter": f"cites:{work_id}," + self.window_filter(window) + filters,
                             "sort": "cited_by_count:desc"}, want)

    def cocitation_count(self, a: str, b: str) -> int:
        """The number of works that cite both ``a`` and ``b`` (OpenAlex ``meta.count``; 0 when missing)."""
        data = self._get("/works", {"filter": f"cites:{a},cites:{b}", "per_page": 1})
        meta = data.get("meta") if isinstance(data, dict) else None
        count = meta.get("count") if isinstance(meta, dict) else None
        return count if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else 0


def _filters(profile: SourceProfile) -> str:
    table = profile.adapter_section.get("filters", {}) or {}
    parts = []
    if table.get("types"):
        parts.append("type:" + "|".join(table["types"]))
    if table.get("venues"):
        parts.append("primary_location.source.id:" + "|".join(table["venues"]))
    if table.get("institutions"):
        parts.append("institutions.id:" + "|".join(table["institutions"]))
    return "".join("," + p for p in parts)


# ---------------------------------------------------------------------------
# The adapter
# ---------------------------------------------------------------------------


class PapersAdapter:
    """Domain ``papers``: authors publish papers; papers cite papers through their reference lists."""

    domain = DOMAIN
    document_types = DOCUMENT_TYPES
    analyses = frozenset({"citations", "claims", "resolution", "rank", "timeline", "event", "statements", "region",
                          "findings"})
    citation_kinds = frozenset({"reference"})
    nouns = Nouns(("paper", "papers"), ("author", "authors"))

    def __init__(self) -> None:
        self._sources: dict[str, dict[str, Any]] = {}
        self._source_by = DEFAULTS["source_by"]

    # -- checks ------------------------------------------------------------

    def check_profile(self, raw: Mapping[str, Any], path: Path) -> list[str]:  # noqa: ARG002
        problems: list[str] = []
        if raw.get("kind") != "index":
            problems.append("kind: a papers profile has kind index")
        shared = {"key", "name", "adapter", "kind", "region", "domains", "aliases", "access"}
        for key in sorted(k for k in raw if k not in shared | PROFILE_TABLES):
            problems.append(f"{key}: not a papers profile field")
        problems += [f"{where}: credential-like keys are not allowed in a profile"
                     for where in _credential_keys(raw) if where != "api.key_env"]
        key_env = (raw.get("api") or {}).get("key_env") if isinstance(raw.get("api"), Mapping) else None
        if key_env is not None and (not isinstance(key_env, str) or not _ENV_NAME.match(key_env)):
            problems.append("api.key_env: must be the name of an environment variable, such as SEMANTIC_SCHOLAR_API_KEY")
        api = raw.get("api", {})
        if not isinstance(api, Mapping):
            return [*problems, "api: must be a table"]
        base = api.get("base_url", "https://api.openalex.org")
        if not isinstance(base, str) or not base.startswith("https://"):
            problems.append("api.base_url: must be an HTTPS URL")
        per_page = api.get("per_page", 100)
        if not isinstance(per_page, int) or isinstance(per_page, bool) or not 1 <= per_page <= 100:
            problems.append("api.per_page: must be a whole number from 1 to 100")
        most = api.get("max_results_per_query", RESULT_LIMIT)
        if not isinstance(most, int) or isinstance(most, bool) or not 1 <= most <= RESULT_LIMIT:
            problems.append(f"api.max_results_per_query: must be a whole number from 1 to {RESULT_LIMIT}")
        filters = raw.get("filters", {})
        if not isinstance(filters, Mapping):
            return [*problems, "filters: must be a table"]
        for key, value in filters.items():
            if key not in ("types", *_FILTER_IDS):
                problems.append(f"filters.{key}: not a papers filter (types, venues, institutions)")
                continue
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                problems.append(f"filters.{key}: must be a list of strings")
                continue
            if key == "types":
                problems += [f"filters.types: {v!r} is not an OpenAlex work type" for v in value
                             if v not in _WORK_TYPES]
            else:
                problems += [f"filters.{key}: {v!r} is not an OpenAlex id" for v in value
                             if not _FILTER_IDS[key].match(v)]
        return problems

    def check_settings(self, raw: Mapping[str, Any]) -> list[str]:
        problems = [f"adapter.{k}: not a papers setting" for k in sorted(set(raw) - SETTINGS_KEYS)]
        seeds = raw.get("seeds", [])
        if not isinstance(seeds, list) or not all(isinstance(s, str) for s in seeds):
            problems.append("adapter.seeds: must be a list of doi:, openalex: or arxiv: ids")
            seeds = []
        problems += [f"adapter.seeds: {s!r} is not a doi:, openalex: or arxiv: id" for s in seeds
                     if not _SEED.match(s)]
        search = raw.get("search", False)
        if not isinstance(search, bool):
            problems.append("adapter.search: must be true or false")
        if not isinstance(raw.get("same_field", True), bool):
            problems.append("adapter.same_field: must be true or false")
        if not isinstance(raw.get("citation_purpose", True), bool):
            problems.append("adapter.citation_purpose: must be true or false")
        for key in ("follow_citations", "follow_references"):
            value = raw.get(key, DEFAULTS[key])
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 2:
                problems.append(f"adapter.{key}: must be 0, 1 or 2")
        for key in ("max_results", "max_citing", "max_references"):
            value = raw.get(key, DEFAULTS[key])
            if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= RESULT_LIMIT:
                problems.append(f"adapter.{key}: must be a whole number from 1 to {RESULT_LIMIT}")
        problems += check_api_limits({k: v for k, v in raw.items() if k in ApiLimits.LIMIT_KEYS}, "adapter")
        if raw.get("source_by", DEFAULTS["source_by"]) not in SOURCE_BY:
            problems.append("adapter.source_by: must be one of " + ", ".join(SOURCE_BY))
        if raw.get("rank", DEFAULTS["rank"]) not in RANKS:
            problems.append('adapter.rank: must be "cocitation" or "cited_by"')
        queries = raw.get("max_rank_queries", DEFAULTS["max_rank_queries"])
        if not isinstance(queries, int) or isinstance(queries, bool) or queries < 0:
            problems.append("adapter.max_rank_queries: must be a whole number of 0 or more")
        if not seeds and search is not True:
            problems.append("adapter.seeds: set seeds, or search = true, or both")
        return problems

    # -- discovery ---------------------------------------------------------

    def discover(self, profile: SourceProfile, window: Window, subject: Subject, settings: CollectSettings,
                 relevance: RelevanceSettings, adapter_settings: Mapping[str, Any], fetcher: Fetcher,  # noqa: ARG002
                 known: KnownDocuments) -> DiscoveryResult:
        s = settings_of(adapter_settings)
        self._source_by = s["source_by"]
        client = OpenAlexClient(profile, fetcher, api_limits(profile, s))
        filters = _filters(profile)
        result = DiscoveryResult()
        reports = {m: MethodReport(m) for m in ("seeds", "search", "references", "citing")}
        seen: set[str] = set()
        payload_dir = Path(fetcher.cache_dir) / PAYLOAD_DIR
        cap = max(0, settings.max_pages_per_source)

        def add(record: Mapping[str, Any], found_by: str, method: str) -> bool:
            work = short_id(record.get("id"))
            if not _WORK_ID.match(work) or work in seen:
                return False
            seen.add(work)
            report = reports[method]
            report.entries_seen += 1
            canonical = WORK_URL + work
            if canonical in known.canonical_urls and doc_id(canonical) not in known.retry_ids:
                result.skipped_known += 1
                return True
            day, _ = _date(record)
            if day is not None and not window.contains(day):
                result.skipped_window += 1
                return False
            if len(result.candidates) >= cap:
                result.skipped_cap += 1
                return False
            payload_dir.mkdir(parents=True, exist_ok=True)
            payload = payload_dir / f"{work}.json"
            payload.write_text(json.dumps(record, sort_keys=True, ensure_ascii=False), encoding="utf-8")
            result.candidates.append(Candidate(
                source=profile.key, url=canonical, canonical_url=canonical, listed_date=day,
                listed_title=record.get("title") or record.get("display_name"), method=method,
                listing_url=client.base + "/works", payload_path=payload, found_by=found_by))
            report.candidates_added += 1
            return True

        roots: list[Mapping[str, Any]] = []
        cocitation = s["rank"] == "cocitation"
        end_year = window.end.year
        queries_used = 0
        uncounted = {"references": 0, "citing": 0}

        def cocited_counts(found: Sequence[Mapping[str, Any]], method: str) -> dict[str, int]:
            """Co-citation counts against the roots, most cited candidates first, within ``max_rank_queries``."""
            nonlocal queries_used
            counts: dict[str, int] = {}
            root_ids = list(dict.fromkeys(short_id(r.get("id")) for r in roots))
            capped = False
            for record in sorted(found, key=lambda r: (-_count(r.get("cited_by_count")), short_id(r.get("id")))):
                work = short_id(record.get("id"))
                pairs = [root for root in root_ids if root != work]
                if not pairs:
                    continue
                if capped or queries_used + len(pairs) > s["max_rank_queries"]:
                    capped = True
                    uncounted[method] += 1
                    continue
                queries_used += len(pairs)
                counts[work] = sum(client.cocitation_count(work, root) for root in pairs)
            return counts

        def ranked(found: Sequence[Mapping[str, Any]], kind: str) -> list[Mapping[str, Any]]:
            counts = cocited_counts(found, kind) if cocitation else None
            return rank_candidates(found, roots, kind=kind, rank=s["rank"], cocited=counts, window_end_year=end_year)

        try:
            for ident in s["seeds"]:
                reports["seeds"].listings_tried += 1
                record = client.work(ident)
                if record is None:
                    reports["seeds"].listings_failed += 1
                    reports["seeds"].notes.append(f"{ident}: not found in OpenAlex")
                    continue
                add(record, "seed", "seeds")
                roots.append(record)
            if s["search"]:
                terms = [subject.name, *subject.aliases]
                reports["search"].listings_tried += 1
                found, left = client.search(terms, window, filters, s["max_results"])
                result.skipped_cap += left
                for record in found:
                    if add(record, "search", "search"):
                        roots.append(record)
            frontier = list(roots)
            for _ in range(s["follow_references"]):
                nxt: list[Mapping[str, Any]] = []
                for record in frontier:
                    ids = [short_id(r) for r in record.get("referenced_works") or [] if isinstance(r, str)]
                    ids = [r for r in dict.fromkeys(ids) if r not in seen]
                    if not ids:
                        continue
                    reports["references"].listings_tried += (len(ids) + MAX_IDS_PER_CALL - 1) // MAX_IDS_PER_CALL
                    # The most cited references first; with same_field, only references in the citing work's field
                    # (reference lists matched by OpenAlex can hold works from unrelated fields).
                    found = [r for r in client.works(ids) if not s["same_field"] or related(record, r)]
                    found = ranked(found, "references")
                    result.skipped_cap += max(0, len(ids) - s["max_references"])
                    nxt += [r for r in found[: s["max_references"]] if add(r, "citation", "references")]
                frontier = nxt
            frontier = list(roots)
            for _ in range(s["follow_citations"]):
                nxt = []
                for record in frontier:
                    reports["citing"].listings_tried += 1
                    want = s["max_citing"] * (CITING_POOL if cocitation else 1)
                    found, left = client.citing(short_id(record.get("id")), window, filters, want)
                    result.skipped_cap += left
                    if cocitation:
                        # A pool of up to three times max_citing, ranked; works already found take no place.
                        pool = [r for r in found if (not s["same_field"] or related(record, r))
                                and short_id(r.get("id")) not in seen]
                        pool = ranked(pool, "citing")
                        result.skipped_cap += max(0, len(pool) - s["max_citing"])
                        found = pool[: s["max_citing"]]
                    nxt += [r for r in found if (not s["same_field"] or related(record, r))
                            and add(r, "citation", "citing")]
                frontier = nxt
        except Budget as exc:
            note = ("the OpenAlex request budget is used up; the rest is left for a later update"
                    if exc.reason == "budget" else f"a request failed: {exc.reason}")
            for report in reports.values():
                if report.listings_tried:
                    report.notes.append(note)
            if exc.reason == "budget":
                fetcher.exhausted_hosts.add(urllib.parse.urlsplit(client.base).hostname or "")
        for method, missed in uncounted.items():
            if missed:
                reports[method].notes.append(
                    f"{missed} candidates ranked without co-citation counts (max_rank_queries reached)")
        result.methods = [reports[m] for m in ("seeds", "search", "references", "citing") if reports[m].listings_tried]
        return result

    # -- reading -----------------------------------------------------------

    def read(self, candidate: Candidate, profile: SourceProfile, window: Window,  # noqa: ARG002
             fetcher: Fetcher) -> ExtractedDocument | Unreadable:  # noqa: ARG002
        try:
            record = json.loads(Path(candidate.payload_path).read_text(encoding="utf-8"))
        except (OSError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
            return Unreadable(candidate, "unreadable")
        if not isinstance(record, dict):
            return Unreadable(candidate, "unreadable")
        try:
            return self.document(record, candidate, profile)
        except (TypeError, ValueError, AttributeError, KeyError):
            return Unreadable(candidate, "unreadable")

    def document(self, record: Mapping[str, Any], candidate: Candidate, profile: SourceProfile) -> ExtractedDocument:
        work = short_id(record.get("id"))
        canonical = WORK_URL + work
        did = doc_id(canonical)
        title = str(record.get("title") or record.get("display_name") or work)
        abstract = rebuild_abstract(record.get("abstract_inverted_index"))
        sentences = split_sentences(abstract) if abstract else []
        day, estimated = _date(record)
        authorships = [a for a in record.get("authorships") or [] if isinstance(a, dict)]
        authors = tuple(str((a.get("author") or {}).get("display_name") or a.get("raw_author_name") or "")
                        for a in authorships)
        location = record.get("primary_location") or {}
        venue = ((location.get("source") or {}).get("display_name") if isinstance(location, dict) else None)
        doi = _doi(record.get("doi"))
        external = tuple(x for x in (f"openalex:{work}", f"doi:{doi}" if doi else None) if x)
        refs = tuple(Reference(f"openalex:{short_id(r)}", None) for r in record.get("referenced_works") or []
                     if isinstance(r, str))
        source = self._source_row(authorships)
        self._sources[did] = source
        return ExtractedDocument(
            id=did, source=source["key"], profile=profile.key, url=canonical, canonical_url=canonical,
            external_ids=external, headline=title, headline_rebuilt=False,
            summary=sentences[0] if sentences else "", authors=tuple(a for a in authors if a), venue=venue,
            published_at=None, date=day.isoformat() if day is not None else None, date_estimated=estimated,
            type=TYPE_MAP.get(str(record.get("type") or ""), "paper"), found_by=candidate.found_by,
            access=candidate.access, text=abstract, sentences=(title, *sentences), links=(), references=refs,
            text_status="full" if abstract else "partial")

    def _source_row(self, authorships: list[dict[str, Any]]) -> dict[str, Any]:
        """The publishing Source by ``source_by``; named as printed on the paper, no other personal details."""
        pick: dict[str, Any] | None = None
        kind = "author"
        if self._source_by == "first_institution":
            kind = "institution"
            for a in authorships:
                institutions = [i for i in a.get("institutions") or [] if isinstance(i, dict) and i.get("id")]
                if institutions:
                    pick = institutions[0]
                    break
        else:
            people = [a.get("author") for a in authorships if isinstance(a.get("author"), dict)
                      and a["author"].get("id")]
            if people:
                pick = people[0] if self._source_by == "first_author" else people[-1]
        if pick is None:
            return {"key": "openalex_unattributed", "name": "No author or institution listed", "region": None,
                    "kind": kind, "in_corpus": True, "access_status": "open", "access_note": ""}
        return {"key": "openalex_" + short_id(pick.get("id")).lower(),
                "name": str(pick.get("display_name") or short_id(pick.get("id"))), "region": None, "kind": kind,
                "in_corpus": True, "access_status": "open", "access_note": ""}

    # -- sources, copies, citations ------------------------------------------

    def source_for(self, doc: ExtractedDocument, profile: SourceProfile) -> dict[str, Any]:  # noqa: ARG002
        row = self._sources.get(doc.id)
        if row is not None:
            return row
        name = doc.authors[0] if doc.authors else "No author or institution listed"
        return {"key": doc.source, "name": name, "region": None, "kind": "author", "in_corpus": True,
                "access_status": "open", "access_note": ""}

    def dedup_rules(self) -> Sequence[Any]:
        return []

    def find_citations(self, doc: ExtractedDocument, ctx: CitationContext) -> list[Citation]:  # noqa: ARG002
        """One ``reference`` citation per entry of the paper's reference list, resolved by external id."""
        return [Citation(from_id=doc.id, to_document=None, to_source=None, kind="reference",
                         resolution="external_id", evidence=ref.external_id, external_id=ref.external_id)
                for ref in doc.references if isinstance(ref, Reference) and ref.external_id]

    def cited_documents(self, citations: Sequence[Any], fetcher: Fetcher) -> list[CitedDocument]:  # noqa: ARG002
        return []

    # -- citation purposes (optional hook) ------------------------------------

    def citation_details(self, documents: Sequence[Mapping[str, Any]], fetcher: Fetcher,
                         settings: Mapping[str, Any],
                         profiles: Mapping[str, SourceProfile] | None = None) -> list[CitationDetail]:
        """Purpose, influence flag and contexts of reference citations, from Semantic Scholar's references of each
        paper (looked up by DOI, else arXiv id). Nothing is requested with ``citation_purpose = false`` or without
        the ``semanticscholar`` profile; a failed request or an unreadable answer gives nothing for that paper.
        The key, when its environment variable is set, is sent in ``x-api-key`` and nowhere else."""
        s = settings_of(settings)
        profile = (profiles or {}).get(PURPOSE_PROFILE)
        if not s["citation_purpose"] or profile is None:
            return []
        api = profile.adapter_section.get("api", {}) or {}
        base = str(api.get("base_url", PURPOSE_BASE)).rstrip("/")
        key = os.environ.get(str(api.get("key_env") or PURPOSE_KEY_ENV)) or None
        limits = api_limits(profile, s)
        sent = 0
        out: list[CitationDetail] = []
        for doc in documents:
            paper = _lookup_id(doc.get("external_ids") or ())
            targets = _target_index(doc.get("references") or {})
            if paper is None or not targets:
                continue
            if limits.max_per_run is not None and sent >= limits.max_per_run:
                break
            url = (f"{base}/paper/{urllib.parse.quote(paper, safe=':/')}/references?"
                   f"fields={PURPOSE_FIELDS}&limit=1000")
            result = fetcher.fetch(url, kind="api", host_interval=limits.min_interval_seconds, api_key=key)
            sent += 0 if result.from_cache else 1
            if result.outcome == "budget" or result.status == 429:
                break
            if result.outcome != "ok" or result.body is None:
                continue
            try:
                data = json.loads(result.body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            out += _details(str(doc.get("id")), data, targets)
        return out


def _lookup_id(external_ids: Iterable[str]) -> str | None:
    """``DOI:<doi>`` from a ``doi:`` external id, else ``ARXIV:<id>`` from an ``arxiv:`` one."""
    ids = [str(x) for x in external_ids]
    for scheme, prefix in (("doi:", "DOI:"), ("arxiv:", "ARXIV:")):
        for ident in ids:
            if ident.lower().startswith(scheme) and ident[len(scheme):].strip():
                return prefix + ident[len(scheme):].strip()
    return None


def _target_index(references: Mapping[str, Iterable[str]]) -> dict[str, str]:
    """Lowercased external id -> target document id, for one paper's reference citations."""
    index: dict[str, str] = {}
    for to_id in sorted(references):
        for ext in references[to_id] or ():
            index.setdefault(str(ext).lower(), to_id)
    return index


def _details(from_id: str, data: Any, targets: Mapping[str, str]) -> list[CitationDetail]:
    """One detail per matched reference of a Semantic Scholar references answer; the rest is left out."""
    items = data.get("data") if isinstance(data, Mapping) else None
    out: dict[str, CitationDetail] = {}
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, Mapping):
            continue
        cited = item.get("citedPaper")
        ext = cited.get("externalIds") if isinstance(cited, Mapping) else None
        if not isinstance(ext, Mapping):
            continue
        keys = []
        if isinstance(ext.get("DOI"), str):
            keys.append("doi:" + ext["DOI"].strip().lower())
        if isinstance(ext.get("ArXiv"), str):
            arxiv = ext["ArXiv"].strip().lower()
            keys += [f"doi:10.48550/arxiv.{arxiv}", f"arxiv:{arxiv}"]
        to_id = next((targets[k] for k in keys if k in targets), None)
        if to_id is None or to_id in out:
            continue
        intents = item.get("intents")
        purpose = tuple(sorted({i for i in intents if isinstance(i, str) and i in PURPOSES})) \
            if isinstance(intents, list) else ()
        contexts = item.get("contexts")
        texts = tuple(c[:MAX_CONTEXT_CHARS] for c in contexts if isinstance(c, str))[:MAX_CONTEXTS] \
            if isinstance(contexts, list) else ()
        out[to_id] = CitationDetail(from_id=from_id, to_id=to_id, purpose=purpose,
                                    influential=item.get("isInfluential") is True, contexts=texts)
    return [out[k] for k in sorted(out)]


def _credential_keys(table: Any, prefix: str = "") -> Iterable[str]:
    if isinstance(table, Mapping):
        for key, value in table.items():
            where = f"{prefix}{key}"
            if where != "key" and _CREDENTIAL.search(str(key)):
                yield where
            yield from _credential_keys(value, where + ".")


__all__ = ["OpenAlexClient", "PapersAdapter", "rebuild_abstract", "short_id"]