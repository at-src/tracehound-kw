"""The files adapter: any collection of dated documents that cite each other, read from plain JSON Lines files
(spec more-adapters, Requirement 5).

A run names a folder in ``[adapter] folder``. ``documents.jsonl`` holds one document per line and
``sources.jsonl`` (optional) one source per line; see the design's Component 4 for the fields. Nothing is
fetched. Each line becomes a candidate whose record is cached in the run's fetch cache, so the usual stages
(collect, cite, claims, resolve, tone, language, rank, export, report) run on it as on any adapter. A line that
is not valid JSON or lacks a required field is recorded as unreadable with the reason.

Documents may carry ready-made ``claims`` and three-rater ``tone`` scores. The claims and tone stages then load
them through the ``imported_claims`` and ``imported_tone`` hooks instead of asking a model.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import statistics
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tracehound.adapters.base import CitationContext, CitedDocument, DocumentType, Nouns, Unreadable
from tracehound.analyse.citations import Citation
from tracehound.analyse.sentences import split_sentences
from tracehound.collect.records import Candidate, DiscoveryResult, ExtractedDocument, Link, MethodReport, doc_id
from tracehound.config import CitedSourceName

if TYPE_CHECKING:
    from tracehound.collect.fetch import Fetcher
    from tracehound.collect.records import KnownDocuments
    from tracehound.config import CollectSettings, RelevanceSettings, Subject, Window
    from tracehound.profiles import SourceProfile

DOMAIN = "files"
DOCUMENTS = "documents.jsonl"
SOURCES = "sources.jsonl"
PAYLOAD_DIR = "files"
TYPES = ("document", "story", "video", "podcast", "opinion", "liveblog", "paper", "preprint", "review", "ruling",
         "article", "post")
DOCUMENT_TYPES = (*(DocumentType(t, True, f"a {t}") for t in TYPES),
                  DocumentType("primary", False, "a primary document cited by other documents"))
KINDS = ("link", "credit", "first_credit", "reference")
SETTINGS_KEYS = frozenset({"folder", "nouns", "min_interval_seconds", "max_per_hour", "max_per_run"})
_SOURCE_HREF = "files-source:"
_ID_HREF = "files-id:"
_KEY = re.compile(r"^[a-z0-9][a-z0-9_]{0,63}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _canonical(record: Mapping[str, Any]) -> str:
    url = record.get("url")
    return str(url) if isinstance(url, str) and url.strip() else f"files:{record['id']}"


def check_document(record: Any) -> str | None:
    """The reason a document line cannot be used, or ``None``."""
    if not isinstance(record, dict):
        return "the line is not a JSON object"
    has_url = isinstance(record.get("url"), str) and record["url"].startswith(("http://", "https://"))
    has_id = isinstance(record.get("id"), (str, int)) and str(record["id"]).strip() != ""
    if not (has_url or has_id):
        return "needs a url (http or https) or an id"
    if not isinstance(record.get("title"), str) or not record["title"].strip():
        return "needs a title"
    if not isinstance(record.get("date"), str) or not _DATE.match(record["date"]):
        return "needs a date as YYYY-MM-DD"
    try:
        datetime.date.fromisoformat(record["date"])
    except ValueError:
        return "the date is not a calendar date"
    if not isinstance(record.get("source"), str) or not _KEY.match(record["source"]):
        return "needs a source key of lowercase letters, digits and _"
    cites = record.get("cites", [])
    if not isinstance(cites, list) or not all(isinstance(c, dict) for c in cites):
        return "cites must be a list of objects"
    for c in cites:
        if c.get("kind", "link") not in KINDS:
            return f"cites: kind must be one of {', '.join(KINDS)}"
        if sum(isinstance(c.get(k), (str, int)) and str(c.get(k)) != "" for k in ("url", "id", "source")) != 1:
            return "cites: each entry names exactly one of url, id or source"
    claims = record.get("claims", [])
    if not isinstance(claims, list) or not all(isinstance(c, dict) and isinstance(c.get("key"), str)
                                               and isinstance(c.get("label"), str) for c in claims):
        return "claims must be a list of objects with key and label"
    tone = record.get("tone")
    if tone is not None and not (isinstance(tone, list) and len(tone) == 3 and all(
            v is None or (isinstance(v, int) and not isinstance(v, bool) and -2 <= v <= 2) for v in tone)):
        return "tone must be three scores from -2 to 2 (null for a missing score)"
    return None


def read_lines(path: Path, max_bytes: int) -> list[tuple[int, Any, str | None]]:
    """``(line number, record, reason)`` per non-empty line; reason is ``None`` for a usable record."""
    if not path.is_file():
        return []
    if path.stat().st_size > max_bytes:
        raise ValueError(f"{path.name} is larger than collect.max_listing_bytes ({max_bytes})")
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            out.append((n, None, f"line {n} is not valid JSON: {exc.msg}"))
            continue
        out.append((n, record, None))
    return out


class FilesAdapter:
    """Domain ``files``: any documents, sources and citations given as JSON Lines files."""

    domain = DOMAIN
    document_types = DOCUMENT_TYPES
    analyses = frozenset({"citations", "claims", "resolution", "tone", "language", "rank", "timeline", "event",
                          "statements", "region", "findings"})
    citation_kinds = frozenset(KINDS)
    nouns = Nouns(("document", "documents"), ("source", "sources"))

    def __init__(self) -> None:
        self._folder: Path | None = None
        self._sources: dict[str, dict[str, Any]] | None = None

    # -- checks ------------------------------------------------------------

    def check_profile(self, raw: Mapping[str, Any], path: Path) -> list[str]:  # noqa: ARG002
        problems = [] if raw.get("kind") == "dataset" else ["kind: a files profile has kind dataset"]
        shared = {"key", "name", "adapter", "kind", "region", "domains", "aliases", "access"}
        return problems + [f"{k}: not a files profile field" for k in sorted(set(raw) - shared)]

    def check_settings(self, raw: Mapping[str, Any]) -> list[str]:
        problems = [f"adapter.{k}: not a files setting" for k in sorted(set(raw) - SETTINGS_KEYS)]
        folder = raw.get("folder")
        if not isinstance(folder, str) or not folder.strip():
            problems.append("adapter.folder: name the folder that holds documents.jsonl")
        else:
            path = Path(folder).expanduser()
            if not (path / DOCUMENTS).is_file():
                problems.append(f"adapter.folder: {folder!r} holds no {DOCUMENTS}")
            else:
                self._use(path.resolve())
        nouns = raw.get("nouns")
        if nouns is not None and not _nouns_ok(nouns):
            problems.append('adapter.nouns: give document = ["singular", "plural"] and source = ["singular", "plural"]')
        return problems

    def _use(self, folder: Path) -> None:
        if folder != self._folder:
            self._folder, self._sources = folder, None

    def nouns_for(self, settings: Mapping[str, Any]) -> Nouns:
        nouns = settings.get("nouns")
        if _nouns_ok(nouns):
            return Nouns(tuple(nouns["document"]), tuple(nouns["source"]))
        return self.nouns

    # -- sources -----------------------------------------------------------

    def _source_rows(self) -> dict[str, dict[str, Any]]:
        if self._sources is None:
            self._sources = {}
            if self._folder is not None:
                for _, record, reason in read_lines(self._folder / SOURCES, 50_000_000):
                    if reason is None and isinstance(record, dict) and isinstance(record.get("key"), str) \
                            and _KEY.match(record["key"]):
                        self._sources[record["key"]] = {
                            "key": record["key"], "name": str(record.get("name") or record["key"]),
                            "region": record.get("region") if isinstance(record.get("region"), str) else None,
                            "kind": str(record.get("kind") or "source"),
                            "domains": tuple(d for d in record.get("domains") or [] if isinstance(d, str) and d)}
        return self._sources

    def shipped_sources(self) -> tuple[CitedSourceName, ...]:
        """Every source in sources.jsonl, so credits to sources that publish nothing in the data resolve."""
        return tuple(CitedSourceName(key=r["key"], name=r["name"], aliases=(), domains=r["domains"], kind=r["kind"],
                                     region=r["region"]) for r in self._source_rows().values())

    def source_for(self, doc: ExtractedDocument, profile: SourceProfile) -> dict[str, Any]:  # noqa: ARG002
        row = self._source_rows().get(doc.source) or {"key": doc.source, "name": doc.source, "region": None,
                                                     "kind": "source"}
        return {k: v for k, v in row.items() if k != "domains"} | {"in_corpus": True, "access_status": "open",
                                                                   "access_note": ""}

    # -- discovery and reading -----------------------------------------------

    def discover(self, profile: SourceProfile, window: Window, subject: Subject,  # noqa: ARG002
                 settings: CollectSettings, relevance: RelevanceSettings,  # noqa: ARG002
                 adapter_settings: Mapping[str, Any], fetcher: Fetcher, known: KnownDocuments) -> DiscoveryResult:
        self._use(Path(str(adapter_settings["folder"])).expanduser().resolve())
        result = DiscoveryResult()
        report = MethodReport("files", listings_tried=1)
        payload_dir = Path(fetcher.cache_dir) / PAYLOAD_DIR
        payload_dir.mkdir(parents=True, exist_ok=True)
        try:
            lines = read_lines(self._folder / DOCUMENTS, settings.max_listing_bytes)
        except ValueError as exc:
            report.listings_failed = 1
            report.notes.append(str(exc))
            result.methods = [report]
            return result
        cap = max(0, settings.max_pages_per_source)
        for n, record, reason in lines:
            report.entries_seen += 1
            reason = reason or check_document(record)
            if reason is None:
                canonical = _canonical(record)
                if canonical in known.canonical_urls and doc_id(canonical) not in known.retry_ids:
                    result.skipped_known += 1
                    continue
                day = datetime.date.fromisoformat(record["date"])
                if not window.contains(day):
                    result.skipped_window += 1
                    continue
            else:
                canonical, day = f"files://{self._folder.name}/line/{n}", None
            if len(result.candidates) >= cap:
                result.skipped_cap += 1
                continue
            payload = payload_dir / (hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24] + ".json")
            payload.write_text(json.dumps({"record": record, "reason": reason, "line": n}, sort_keys=True,
                                          ensure_ascii=False), encoding="utf-8")
            result.candidates.append(Candidate(
                source=profile.key, url=canonical, canonical_url=canonical, listed_date=day,
                listed_title=record.get("title") if isinstance(record, dict) else None, method="files",
                listing_url=(self._folder / DOCUMENTS).as_uri(), payload_path=payload, found_by="seed"))
            report.candidates_added += 1
        result.methods = [report]
        return result

    def read(self, candidate: Candidate, profile: SourceProfile, window: Window,  # noqa: ARG002
             fetcher: Fetcher) -> ExtractedDocument | Unreadable:
        try:
            payload = json.loads(Path(candidate.payload_path).read_text(encoding="utf-8"))
        except (OSError, TypeError, json.JSONDecodeError):
            return Unreadable(candidate, "unreadable")
        if payload.get("reason"):
            return Unreadable(candidate, f"invalid: {payload['reason']}")
        record = payload["record"]
        canonical = _canonical(record)
        text = record.get("text") if isinstance(record.get("text"), str) else ""
        summary = record.get("summary") if isinstance(record.get("summary"), str) else ""
        links = []
        for c in record.get("cites", []):
            kind = c.get("kind", "link")
            evidence = str(c.get("evidence") or "")
            if c.get("source") is not None:
                href = _SOURCE_HREF + str(c["source"])
            elif c.get("id") is not None:
                href = _ID_HREF + str(c["id"])
            else:
                href = str(c["url"])
            links.append(Link(href, f"{kind}|{evidence}", _sentence(c)))
        sentences = split_sentences(text) if text else (split_sentences(summary) if summary else [])
        external = (f"files:{record['id']}",) if record.get("id") is not None else ()
        type_ = record.get("type") if record.get("type") in {t.name for t in DOCUMENT_TYPES} else "document"
        authors = tuple(str(a) for a in record.get("authors") or [] if isinstance(a, str))
        return ExtractedDocument(
            id=doc_id(canonical), source=record["source"], profile=profile.key, url=canonical,
            canonical_url=canonical, external_ids=external, headline=record["title"], headline_rebuilt=False,
            summary=summary or (sentences[0] if sentences else ""), authors=authors, venue=None, published_at=None,
            date=record["date"], date_estimated=bool(record.get("date_estimated")), type=type_,
            found_by=candidate.found_by, access="direct", text=text, sentences=(record["title"], *sentences),
            links=tuple(links), references=(),
            text_status="full" if len(text) >= fetcher.settings.min_full_text_chars else "partial")

    # -- copies and citations ------------------------------------------------

    def dedup_rules(self) -> Sequence[Any]:
        return []

    def find_citations(self, doc: ExtractedDocument, ctx: CitationContext) -> list[Citation]:  # noqa: ARG002
        out = []
        for link in doc.links:
            kind, _, evidence = str(link.anchor_text).partition("|")
            kind = kind if kind in KINDS else "link"
            href = str(link.href)
            if href.startswith(_SOURCE_HREF):
                index = link.sentence_index if link.sentence_index is not None else 0
                out.append(Citation(from_id=doc.id, to_document=None, to_source=href[len(_SOURCE_HREF):],
                                    kind=kind if kind in ("credit", "first_credit") else "credit",
                                    resolution="name", evidence=evidence or href[len(_SOURCE_HREF):],
                                    sentence_indexes=(index,), sentence_index=index))
            elif href.startswith(_ID_HREF):
                ident = "files:" + href[len(_ID_HREF):]
                out.append(Citation(from_id=doc.id, to_document=None, to_source=None,
                                    kind=kind if kind in ("link", "reference") else "reference",
                                    resolution="external_id", evidence=evidence or ident, external_id=ident))
            else:
                out.append(Citation(from_id=doc.id, to_document=None, to_source=None,
                                    kind=kind if kind in ("link", "reference") else "link", resolution="url",
                                    evidence=evidence or href, href=href))
        return out

    def cited_documents(self, citations: Sequence[Any], fetcher: Fetcher) -> list[CitedDocument]:  # noqa: ARG002
        return []

    # -- imported analyses ---------------------------------------------------

    def _records(self, settings: Mapping[str, Any]) -> list[dict[str, Any]]:
        self._use(Path(str(settings["folder"])).expanduser().resolve())
        return [r for _, r, reason in read_lines(self._folder / DOCUMENTS, 2_000_000_000)
                if reason is None and check_document(r) is None]

    def imported_claims(self, settings: Mapping[str, Any]) -> tuple[list[dict], list[dict]] | None:
        """Claim and CARRIES rows from the documents' ``claims``, or ``None`` when no document has any."""
        claims: dict[str, str] = {}
        carries = []
        for r in self._records(settings):
            for c in r.get("claims") or []:
                claims.setdefault(c["key"], c["label"])
                carries.append({"doc_id": doc_id(_canonical(r)), "claim_key": c["key"],
                                "sentence_indexes": [c["sentence"]] if _placed(c) else [], "quotes": []})
        if not claims:
            return None
        return ([{"key": k, "label": claims[k], "groups": [], "generation": 1} for k in sorted(claims)],
                sorted(carries, key=lambda x: (x["doc_id"], x["claim_key"])))

    def imported_tone(self, settings: Mapping[str, Any]) -> list[dict] | None:
        """``set_tone`` rows from the documents' three rater scores, or ``None`` when no document has any."""
        rows = []
        for r in self._records(settings):
            scores = r.get("tone")
            got = [v for v in scores or [] if isinstance(v, int)]
            if not got:
                continue
            rows.append({"id": doc_id(_canonical(r)), "tone": statistics.median_low(sorted(got)),
                         "tone_raters": len(got), "tone_spread": max(got) - min(got),
                         "tone_scores": [v if isinstance(v, int) else -99 for v in scores]})
        return sorted(rows, key=lambda x: x["id"]) or None


def _sentence(entry: Mapping[str, Any]) -> int:
    """The sentence a claim or credit is tied to: its ``sentence`` (0 is the title), or the title when not given."""
    value = entry.get("sentence")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _placed(entry: Mapping[str, Any]) -> bool:
    """True when a claim entry says which sentence it is in. An unplaced claim gets no framing."""
    value = entry.get("sentence")
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _nouns_ok(nouns: Any) -> bool:
    return isinstance(nouns, Mapping) and all(
        isinstance(nouns.get(k), list) and len(nouns[k]) == 2 and all(isinstance(w, str) and w for w in nouns[k])
        for k in ("document", "source"))


__all__ = ["FilesAdapter", "check_document", "read_lines"]