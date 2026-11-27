"""The courts adapter: US court opinions from CourtListener, traced through the opinions they cite (outline spec
``more-adapters``, Requirement 1).

Domain ``courts``: a court publishes rulings (opinion clusters); rulings cite
rulings through the opinions they cite. CourtListener (Free Law Project)
covers US federal and state courts. Its API needs a free token that the user
obtains and supplies through an environment variable named by
``[adapter] token_env`` (default ``COURTLISTENER_API_TOKEN``); a missing token
exits USAGE naming the variable before any request is sent. tracehound never
ships a token, and the token is sent only to the API host, never cached or
logged.

Discovery, for the one ``courtlistener`` profile, through the v4 search API:

1. **Seeds** (``seeds = ["cluster:9986254"]``), one lookup each.
2. **Search** (``search = true``): rulings filed within the window that mention
   the subject name or an alias, up to ``max_results``.
3. **Cited rulings** (``follow_references = n``, default 1): the rulings whose
   opinions the rulings found so far cite, the ``max_references`` most cited
   of them per ruling, for ``n`` hops upstream. Older rulings are kept only
   when they fall inside the window.
4. **Citing rulings** (``follow_citations = n``, default 1): rulings filed within
   the window that cite each seed or search result, the ``max_citing`` most
   cited first, for ``n`` hops downstream, optionally limited to ``courts``.

Each search result holds the ruling's metadata, syllabus, opinion snippets and
cited opinion ids; it is cached as ``<cache>/courtlistener/<cluster>.json`` and
handed on in ``Candidate.payload_path``. Rulings are read in part (syllabus
and snippets, not the full opinion text). Each cited opinion becomes a
``reference`` citation resolved by external id
(``courtlistener:opinion:<id>``); a citation to a ruling not collected is not
written.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import urllib.parse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tracehound.adapters.base import (ApiLimits, CitationContext, CitedDocument, DocumentType, Nouns, Unreadable,
                                      api_limits, check_api_limits)
from tracehound.analyse.citations import Citation
from tracehound.analyse.sentences import split_sentences
from tracehound.collect.records import Candidate, DiscoveryResult, ExtractedDocument, MethodReport, Reference, doc_id
from tracehound.errors import UsageError

if TYPE_CHECKING:
    from tracehound.collect.fetch import Fetcher
    from tracehound.collect.records import KnownDocuments
    from tracehound.config import CollectSettings, RelevanceSettings, Subject, Window
    from tracehound.profiles import SourceProfile

DOMAIN = "courts"
RULING_URL = "https://www.courtlistener.com/opinion/"
PAYLOAD_DIR = "courtlistener"
IDS_PER_CALL = 12
DEFAULT_TOKEN_ENV = "COURTLISTENER_API_TOKEN"
DOCUMENT_TYPES = (
    DocumentType("opinion", True, "a court ruling (opinion cluster)"),
    DocumentType("primary", False, "a primary document cited by rulings"),
)
SETTINGS_KEYS = frozenset({"seeds", "search", "follow_citations", "follow_references", "max_results", "max_citing",
                           "max_references", "token_env", "courts", *ApiLimits.LIMIT_KEYS})
DEFAULTS: dict[str, Any] = {"seeds": [], "search": False, "follow_citations": 1, "follow_references": 1,
                            "max_results": 20, "max_citing": 10, "max_references": 10,
                            "token_env": DEFAULT_TOKEN_ENV, "courts": []}
PROFILE_TABLES = frozenset({"api"})
_SEED = re.compile(r"^cluster:\d+$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_COURT = re.compile(r"^[a-z0-9]{2,20}$")
_TAG = re.compile(r"<[^>]+>")
_CREDENTIAL = re.compile(r"token$|secret|password|api_key|apikey", re.IGNORECASE)


def _us_date(day: datetime.date) -> str:
    return day.strftime("%m/%d/%Y")


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", _TAG.sub("", str(text or ""))).strip()


def _day(value: Any) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _opinion_ids(record: Mapping[str, Any]) -> list[int]:
    return [int(o["id"]) for o in record.get("opinions") or [] if isinstance(o, dict) and isinstance(o.get("id"), int)]


def _cited(record: Mapping[str, Any]) -> list[int]:
    out: list[int] = []
    for o in record.get("opinions") or []:
        if isinstance(o, dict):
            out += [int(c) for c in o.get("cites") or [] if isinstance(c, int) and int(c) not in out]
    return out


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def settings_of(raw: Mapping[str, Any]) -> dict[str, Any]:
    return DEFAULTS | {k: v for k, v in raw.items() if k in SETTINGS_KEYS}


class Stop(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class CourtListenerClient:
    """Search requests to CourtListener's v4 API through the shared fetcher, with the user's token."""

    def __init__(self, profile: SourceProfile, fetcher: Fetcher, token: str, limits: ApiLimits | None = None) -> None:
        api = profile.adapter_section.get("api", {}) or {}
        self.base = str(api.get("base_url", "https://www.courtlistener.com/api/rest/v4")).rstrip("/")
        self.host = urllib.parse.urlsplit(self.base).hostname
        self.limits = limits or api_limits(profile, {})
        self.interval = self.limits.min_interval_seconds
        self.requests = 0
        self.fetcher = fetcher
        self._auth = f"Token {token}"
        self.failed = 0

    def _get(self, url: str) -> dict[str, Any]:
        if urllib.parse.urlsplit(url).hostname != self.host:
            raise Stop("unreadable")
        if self.limits.max_per_run is not None and self.requests >= self.limits.max_per_run:
            raise Stop(f"budget: the run's limit of {self.limits.max_per_run} requests is reached")
        self.requests += 1
        result = self.fetcher.fetch(url, kind="api", host_interval=self.interval, authorization=self._auth,
                                    api_terms=self.limits.api_terms)
        if result.outcome == "budget" or result.status == 429:
            raise Stop("budget: " + (result.reason or "the server's request limit is reached"))
        if result.outcome != "ok" or result.body is None:
            raise Stop(result.outcome)
        try:
            data = json.loads(result.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise Stop("unreadable") from None
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise Stop("unreadable")
        return data

    def search(self, params: Mapping[str, Any], want: int) -> tuple[list[dict[str, Any]], int]:
        """Up to ``want`` rulings for one search; returns them and the count left out."""
        url = f"{self.base}/search/?{urllib.parse.urlencode({'type': 'o', **params})}"
        rows: list[dict[str, Any]] = []
        total = 0
        visited: set[str] = set()
        while url and len(rows) < want and url not in visited:
            visited.add(url)
            data = self._get(url)
            total = data["count"] if isinstance(data.get("count"), int) else len(data["results"])
            page = [r for r in data["results"] if isinstance(r, dict) and isinstance(r.get("cluster_id"), int)]
            if not page:
                break
            rows += page
            nxt = data.get("next")
            # The token goes only to the API's own search endpoint over HTTPS.
            url = nxt if isinstance(nxt, str) and nxt.startswith(self.base + "/search/") else None
        return rows[:want], max(0, total - len(rows[:want]))

    def by_opinion_ids(self, ids: Sequence[int]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for start in range(0, len(ids), IDS_PER_CALL):
            chunk = ids[start:start + IDS_PER_CALL]
            try:
                found, _ = self.search({"q": "id:(" + " OR ".join(str(i) for i in chunk) + ")"}, len(chunk))
            except Stop as exc:
                if exc.reason.startswith("budget"):
                    raise
                self.failed += len(chunk)       # a slow or failed lookup leaves these rulings out; the rest go on
                continue
            out += found
        return out


class CourtsAdapter:
    """Domain ``courts``: courts publish rulings; rulings cite rulings through the opinions they cite."""

    domain = DOMAIN
    document_types = DOCUMENT_TYPES
    analyses = frozenset({"citations", "claims", "resolution", "rank", "timeline", "event", "statements", "region",
                          "findings"})
    citation_kinds = frozenset({"reference"})
    nouns = Nouns(("ruling", "rulings"), ("court", "courts"))

    def __init__(self) -> None:
        self._sources: dict[str, dict[str, Any]] = {}

    # -- checks ------------------------------------------------------------

    def check_profile(self, raw: Mapping[str, Any], path: Path) -> list[str]:  # noqa: ARG002
        problems: list[str] = []
        if raw.get("kind") != "index":
            problems.append("kind: a courts profile has kind index")
        shared = {"key", "name", "adapter", "kind", "region", "domains", "aliases", "access"}
        problems += [f"{k}: not a courts profile field" for k in sorted(k for k in raw if k not in shared | PROFILE_TABLES)]
        api = raw.get("api", {})
        if not isinstance(api, Mapping):
            return [*problems, "api: must be a table"]
        problems += [f"api.{k}: not an api field" for k in sorted(set(api) - {"base_url", "access_rule", "terms_url",
                                                                              "limits"})]
        if "access_rule" in api and api["access_rule"] != "api_terms":
            problems.append("api.access_rule: the only value is api_terms")
        if "limits" in api:
            problems += check_api_limits(api["limits"], "api.limits")
        problems += [f"api.{k}: credential-like keys are not allowed in a profile" for k in api if _CREDENTIAL.search(k)]
        base = api.get("base_url", "https://www.courtlistener.com/api/rest/v4")
        if not isinstance(base, str) or not base.startswith("https://"):
            problems.append("api.base_url: must be an HTTPS URL")
        return problems

    def check_settings(self, raw: Mapping[str, Any]) -> list[str]:
        problems = [f"adapter.{k}: not a courts setting" for k in sorted(set(raw) - SETTINGS_KEYS)]
        seeds = raw.get("seeds", [])
        if not isinstance(seeds, list) or not all(isinstance(s, str) for s in seeds):
            problems.append("adapter.seeds: must be a list of cluster:<id> values")
            seeds = []
        problems += [f"adapter.seeds: {s!r} is not a cluster:<id> value" for s in seeds if not _SEED.match(s)]
        search = raw.get("search", False)
        if not isinstance(search, bool):
            problems.append("adapter.search: must be true or false")
        for key in ("follow_citations", "follow_references"):
            value = raw.get(key, DEFAULTS[key])
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 2:
                problems.append(f"adapter.{key}: must be 0, 1 or 2")
        for key in ("max_results", "max_citing", "max_references"):
            value = raw.get(key, DEFAULTS[key])
            if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 500:
                problems.append(f"adapter.{key}: must be a whole number from 1 to 500")
        problems += check_api_limits({k: v for k, v in raw.items() if k in ApiLimits.LIMIT_KEYS}, "adapter")
        env = raw.get("token_env", DEFAULT_TOKEN_ENV)
        if not isinstance(env, str) or not _ENV_NAME.match(env):
            problems.append("adapter.token_env: must be an environment variable name such as COURTLISTENER_API_TOKEN")
        courts = raw.get("courts", [])
        if not isinstance(courts, list) or not all(isinstance(c, str) and _COURT.match(c) for c in courts):
            problems.append("adapter.courts: must be a list of CourtListener court ids such as scotus or ca9")
        if not seeds and search is not True:
            problems.append("adapter.seeds: set seeds, or search = true, or both")
        return problems

    # -- discovery ---------------------------------------------------------

    def discover(self, profile: SourceProfile, window: Window, subject: Subject, settings: CollectSettings,
                 relevance: RelevanceSettings, adapter_settings: Mapping[str, Any], fetcher: Fetcher,  # noqa: ARG002
                 known: KnownDocuments) -> DiscoveryResult:
        s = settings_of(adapter_settings)
        token = os.environ.get(s["token_env"], "").strip()
        if not token:
            raise UsageError(f"adapter.token_env: the environment variable {s['token_env']} is not set; set it to "
                             "your CourtListener API token", code="usage.token", field="adapter.token_env")
        client = CourtListenerClient(profile, fetcher, token, api_limits(profile, s))
        window_params = {"filed_after": _us_date(window.start), "filed_before": _us_date(window.end)}
        courts = {"court": " ".join(s["courts"])} if s["courts"] else {}
        result = DiscoveryResult()
        reports = {m: MethodReport(m) for m in ("seeds", "search", "references", "citing")}
        seen: set[int] = set()
        payload_dir = Path(fetcher.cache_dir) / PAYLOAD_DIR
        cap = max(0, settings.max_pages_per_source)

        def add(record: Mapping[str, Any], found_by: str, method: str) -> bool:
            cluster = int(record["cluster_id"])
            if cluster in seen:
                return False
            seen.add(cluster)
            reports[method].entries_seen += 1
            canonical = f"{RULING_URL}{cluster}/"
            if canonical in known.canonical_urls and doc_id(canonical) not in known.retry_ids:
                result.skipped_known += 1
                return True
            day = _day(record.get("dateFiled"))
            if day is not None and not window.contains(day):
                result.skipped_window += 1
                return False
            if len(result.candidates) >= cap:
                result.skipped_cap += 1
                return False
            payload_dir.mkdir(parents=True, exist_ok=True)
            payload = payload_dir / f"{cluster}.json"
            payload.write_text(json.dumps(record, sort_keys=True, ensure_ascii=False), encoding="utf-8")
            result.candidates.append(Candidate(
                source=profile.key, url=canonical, canonical_url=canonical, listed_date=day,
                listed_title=record.get("caseName"), method=method, listing_url=client.base + "/search/",
                payload_path=payload, found_by=found_by))
            reports[method].candidates_added += 1
            return True

        roots: list[Mapping[str, Any]] = []
        try:
            for seed in s["seeds"]:
                reports["seeds"].listings_tried += 1
                found, _ = client.search({"q": "cluster_id:" + seed.split(":", 1)[1]}, 1)
                if not found:
                    reports["seeds"].listings_failed += 1
                    reports["seeds"].notes.append(f"{seed}: not found in CourtListener")
                    continue
                add(found[0], "seed", "seeds")
                roots.append(found[0])
            if s["search"]:
                reports["search"].listings_tried += 1
                terms = " OR ".join(f'"{t}"' for t in (subject.name, *subject.aliases) if t)
                found, left = client.search({"q": terms, **window_params, **courts}, s["max_results"])
                result.skipped_cap += left
                roots += [r for r in found if add(r, "search", "search")]
            frontier = list(roots)
            for _ in range(s["follow_references"]):
                nxt: list[Mapping[str, Any]] = []
                for record in frontier:
                    ids = _cited(record)
                    if not ids:
                        continue
                    reports["references"].listings_tried += (len(ids) + IDS_PER_CALL - 1) // IDS_PER_CALL
                    cited = sorted(client.by_opinion_ids(ids), key=lambda r: (-_count(r.get("citeCount")),
                                                                             int(r["cluster_id"])))
                    result.skipped_cap += max(0, len(cited) - s["max_references"])
                    nxt += [r for r in cited[: s["max_references"]] if add(r, "citation", "references")]
                frontier = nxt
            frontier = list(roots)
            for _ in range(s["follow_citations"]):
                nxt = []
                for record in frontier:
                    ids = _opinion_ids(record)
                    if not ids:
                        continue
                    reports["citing"].listings_tried += 1
                    found, left = client.search({"q": "cites:(" + " OR ".join(str(i) for i in ids) + ")",
                                                 "order_by": "citeCount desc", **window_params, **courts},
                                                s["max_citing"])
                    result.skipped_cap += left
                    nxt += [r for r in found if add(r, "citation", "citing")]
                frontier = nxt
        except Stop as exc:
            note = (f"stopped: {exc.reason.removeprefix('budget: ')}; run update later to continue, or raise the "
                    "limits if your plan allows" if exc.reason.startswith("budget") else f"a request failed: {exc.reason}")
            for report in reports.values():
                if report.listings_tried:
                    report.notes.append(note)
        reports["seeds"].notes.append(f"{client.requests} requests, one every {client.interval:g} seconds")
        if client.failed:
            reports["references"].notes.append(f"{client.failed} cited opinions could not be looked up")
        result.methods = [reports[m] for m in ("seeds", "search", "references", "citing") if reports[m].listings_tried]
        return result

    # -- reading -----------------------------------------------------------

    def read(self, candidate: Candidate, profile: SourceProfile, window: Window,  # noqa: ARG002
             fetcher: Fetcher) -> ExtractedDocument | Unreadable:  # noqa: ARG002
        try:
            record = json.loads(Path(candidate.payload_path).read_text(encoding="utf-8"))
        except (OSError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
            return Unreadable(candidate, "unreadable")
        if not isinstance(record, dict) or not isinstance(record.get("cluster_id"), int):
            return Unreadable(candidate, "unreadable")
        try:
            return self.document(record, candidate, profile)
        except (TypeError, ValueError, AttributeError, KeyError):
            return Unreadable(candidate, "unreadable")

    def document(self, record: Mapping[str, Any], candidate: Candidate, profile: SourceProfile) -> ExtractedDocument:
        cluster = int(record["cluster_id"])
        canonical = f"{RULING_URL}{cluster}/"
        did = doc_id(canonical)
        title = _clean(record.get("caseName")) or f"Ruling {cluster}"
        parts = [_clean(record.get("syllabus"))]
        parts += [_clean(o.get("snippet")) for o in record.get("opinions") or [] if isinstance(o, dict)]
        text = "\n\n".join(p for p in parts if p)
        sentences = split_sentences(text) if text else []
        cites = record.get("citation")
        citation = ", ".join(str(c) for c in cites if c) if isinstance(cites, list) else ""
        day = _day(record.get("dateFiled"))
        court_id = str(record.get("court_id") or "unknown")
        source = {"key": "court_" + re.sub(r"[^a-z0-9]", "", court_id.lower()),
                  "name": _clean(record.get("court")) or court_id, "region": "US", "kind": "court",
                  "in_corpus": True, "access_status": "open", "access_note": ""}
        self._sources[did] = source
        external = (f"courtlistener:cluster:{cluster}",
                    *(f"courtlistener:opinion:{i}" for i in _opinion_ids(record)))
        refs = tuple(Reference(f"courtlistener:opinion:{i}", None) for i in _cited(record))
        judges = tuple(j.strip() for j in str(record.get("judge") or "").split(",") if j.strip())
        return ExtractedDocument(
            id=did, source=source["key"], profile=profile.key, url=canonical, canonical_url=canonical,
            external_ids=external, headline=title, headline_rebuilt=False,
            summary=(sentences[0] if sentences else citation), authors=judges, venue=citation or None,
            published_at=None, date=day.isoformat() if day is not None else None, date_estimated=False,
            type="opinion", found_by=candidate.found_by, access=candidate.access, text=text,
            sentences=(title, *sentences), links=(), references=refs, text_status="partial")

    def source_for(self, doc: ExtractedDocument, profile: SourceProfile) -> dict[str, Any]:  # noqa: ARG002
        return self._sources.get(doc.id) or {"key": doc.source, "name": doc.source.removeprefix("court_"),
                                             "region": "US", "kind": "court", "in_corpus": True,
                                             "access_status": "open", "access_note": ""}

    def dedup_rules(self) -> Sequence[Any]:
        return []

    def find_citations(self, doc: ExtractedDocument, ctx: CitationContext) -> list[Citation]:  # noqa: ARG002
        return [Citation(from_id=doc.id, to_document=None, to_source=None, kind="reference",
                         resolution="external_id", evidence=ref.external_id, external_id=ref.external_id)
                for ref in doc.references if isinstance(ref, Reference) and ref.external_id]

    def cited_documents(self, citations: Sequence[Any], fetcher: Fetcher) -> list[CitedDocument]:  # noqa: ARG002
        return []


__all__ = ["CourtListenerClient", "CourtsAdapter"]