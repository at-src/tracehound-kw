"""The collection driver and the ``collect`` subcommand (Requirements 4.5, 4.6, 8.1-8.10, 10.4, 12.1-12.8, 43.1-43.7).

``collect`` runs, for each included source profile, the adapter's
``discover`` and then ``read`` for each candidate. Profiles run in parallel,
one worker per profile and at most ``collect.max_hosts_in_parallel`` at a
time; every graph call happens on the calling thread after the workers end.

Read documents are checked against the window, then for relevance (seed,
citation, link-list and upstream documents are exempt), then collapsed into
copies across all profiles together. Kept documents, unreadable candidates
(kept with their reason) and primary documents are written to the graph with
their Sources and PUBLISHED relationships, and each profile's completeness
record is checked and written.

The run folder gets ``collect/candidates.jsonl``, ``extracted.jsonl`` (local
only, with full text), ``signatures.jsonl``, ``copies.jsonl``,
``discovery.json`` and ``completeness.json``, each written in a fixed order.
Rows carry their generation and scope (the profile key, ``seed`` or
``link_list``); running collect again replaces the rows of the same
generation and scope, so a rerun over the same cache leaves the graph and
every count unchanged.
"""

from __future__ import annotations

import argparse
import dataclasses
import re
import datetime
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tracehound.adapters.base import Unreadable
from tracehound.cli import Command, CommandResult, Context, register
from tracehound.collect import link_list as ll
from tracehound.collect.autoprofile import AUTO_DOMAIN, AUTO_KIND, AutoProfileResult, build_profile, \
    is_primary_domain, linked_domains, profile_key, profile_toml
from tracehound.collect.completeness import COUNT_FIELDS, Completeness, graph_rows, load_records, merge_records, \
    method_dict, save_records
from tracehound.collect.dedup import MAX_COPY_URLS, StoredSignature, collapse, signature_of
from tracehound.collect.fetch import Fetcher
from tracehound.collect.primary import ExtractHook, collect_primary, default_extract, host_of, primary_source_for
from tracehound.collect.records import Candidate, KnownDocuments, MethodReport, doc_id
from tracehound.collect.relevance import relevance
from tracehound.collect.rows import document_row, source_row
from tracehound.collect.wayback import BudgetBook
from tracehound.config import RunConfig, check_seed_url, count_mentions, load_run_config, write_run_config
from tracehound.errors import ExitCode, UsageError
from tracehound.graph.interface import GraphStore

COLLECT_DIR = "collect"
CACHE_DIR = "cache"
SEED_SCOPE = "seed"
LINK_LIST_SCOPE = "link_list"

# seed_reader(config=..., fetcher=..., profiles=..., known=..., generation=..., link_list_urls=None)
#   -> (documents read, one record per page considered, whether max_upstream_pages was reached)
# A page record holds url, canonical_url, depth, seed, owner (an included profile key or None), source,
# found_by, role (seed | upstream | primary | reference, None when not read), outcome (read |
# missing:<reason> | skipped_cap), document_id and access. Called a second time with ``link_list_urls``
# to read the link-list entries that --add-missing adds.
SeedReader = Callable[..., "tuple[list[Any], list[dict[str, Any]], bool]"]
SEEDS_PROFILE_KEY = "seeds"
SITE_KIND = "site"
DOMAIN_NEWS = AUTO_DOMAIN


@dataclass(frozen=True)
class ChangeSet:
    """What one collect call changed."""

    generation: int
    new_ids: tuple[str, ...]
    upgraded_ids: tuple[str, ...]
    copy_updates: Mapping[str, tuple[str, ...]]   # stored kept document id -> canonical URLs of new copies
    partial: bool
    completeness: Mapping[str, Completeness] = field(default_factory=dict)
    recall: tuple[ll.Recall, ...] = ()
    seed_counts: Mapping[str, int] = field(default_factory=dict)
    primary: tuple[str, ...] = ()
    auto_profiles: tuple[str, ...] = ()               # keys of automatic profiles built in this call
    refused_profiles: Mapping[str, str] = field(default_factory=dict)   # key -> refusal reason
    primary_domains: tuple[str, ...] = ()             # linked domains left out as primary sources (Req 11.3)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    raise TypeError(f"cannot write {type(value).__name__} to JSON")


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=_json_default)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(_dumps(r) + "\n" for r in rows), encoding="utf-8", newline="\n")


def _plain(value: Any) -> dict[str, Any]:
    """A record as a JSON-ready dict (dates as ISO text, paths as text)."""
    data = dataclasses.asdict(value) if dataclasses.is_dataclass(value) else dict(value)
    return json.loads(_dumps(data))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@dataclass
class _Item:
    """One read document on its way through window, relevance and copy checks."""

    scope: str
    profile: str | None
    doc: Any
    record: dict[str, Any]
    mentions: int = 0
    outcome: str = ""
    kept: str | None = None
    rule: str | None = None


def _day(text: Any) -> datetime.date | None:
    if not text:
        return None
    try:
        return datetime.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _candidate_record(generation: int, scope: str, candidate: Any) -> dict[str, Any]:
    listed = getattr(candidate, "listed_date", None)
    return {
        "generation": generation, "scope": scope, "source": getattr(candidate, "source", None),
        "url": candidate.url, "canonical_url": candidate.canonical_url,
        "method": getattr(candidate, "method", None), "listing_url": getattr(candidate, "listing_url", None),
        "listed_date": listed.isoformat() if isinstance(listed, datetime.date) else listed,
        "listed_title": getattr(candidate, "listed_title", None), "found_by": getattr(candidate, "found_by", None),
        "access": getattr(candidate, "access", None), "outcome": None,
        "document_id": doc_id(candidate.canonical_url),
    }


def _effective_known(known: KnownDocuments, extra_urls: Iterable[str]) -> KnownDocuments:
    """``known`` without the documents to retry, plus the canonical URLs of documents read from seeds."""
    retry = known.retry_ids
    urls = {u for u in known.canonical_urls if doc_id(u) not in retry} | set(extra_urls)
    return dataclasses.replace(known, ids=frozenset(known.ids - retry), canonical_urls=frozenset(urls))


def _replaced(row: Mapping[str, Any], generation: int, scopes: set[str]) -> bool:
    return row.get("generation") == generation and row.get("scope") in scopes


def _unreadable_row(candidate: Any, reason: str, generation: int, profile: str | None, found_by: str) -> dict:
    return document_row(
        id=doc_id(candidate.canonical_url), status="unreadable", counted=False, reason=reason, url=candidate.url,
        canonical_url=candidate.canonical_url, external_ids=[], profile=profile,
        date=(candidate.listed_date.isoformat() if isinstance(getattr(candidate, "listed_date", None), datetime.date)
              else None),
        headline=getattr(candidate, "listed_title", None), found_by=found_by,
        access=getattr(candidate, "access", None) or "direct", generation=generation)


def _kept_row(data: Mapping[str, Any], copies: Sequence[Mapping[str, Any]], generation: int,
              config: RunConfig, mentions: int | None) -> dict[str, Any]:
    """The Document row of a kept document from its extracted fields and every copy collapsed into it."""
    own = data["canonical_url"]
    dates = [c["published_at"] for c in copies if c.get("published_at")]
    earliest = min(dates) if dates else None
    if earliest is not None and data.get("published_at") and earliest >= data["published_at"]:
        earliest = None
    summary = data.get("summary") or ""
    return document_row(
        id=data["id"], status="ok", counted=data.get("type") != "primary", type=data.get("type"),
        text_status=data.get("text_status"), reason=None, url=data.get("url"), canonical_url=own,
        external_ids=list(data.get("external_ids") or []), profile=data.get("profile"), date=data.get("date"),
        published_at=data.get("published_at"), date_estimated=bool(data.get("date_estimated")),
        headline=data.get("headline"), headline_rebuilt=bool(data.get("headline_rebuilt")), summary=summary,
        authors=list(data.get("authors") or []), venue=data.get("venue"), found_by=data.get("found_by"),
        access=data.get("access"), generation=generation, copies=len(copies),
        copy_sources=sorted({str(c["source"]) for c in copies if c.get("source")}),
        copy_urls=sorted({c["canonical_url"] for c in copies if c["canonical_url"] != own})[:MAX_COPY_URLS],
        earliest_copy_at=earliest, subject_mentions=mentions,
        word_count=len(str(data.get("text") or "").split()))


def _text_row(did: str, text: Any) -> dict[str, Any]:
    """The Text row of a kept document: its full extracted text, the same as in ``extracted.jsonl``."""
    return {"doc_id": did, "text": str(text or "")}


def _signature_row(sig: StoredSignature, generation: int, scope: str) -> dict[str, Any]:
    return {"generation": generation, "scope": scope, "id": sig.id, "keys": list(sig.keys),
            "minhash": list(sig.minhash), "published_at": sig.published_at}


def _signature(row: Mapping[str, Any]) -> StoredSignature:
    return StoredSignature(row["id"], tuple(row["keys"]), tuple(row["minhash"]), row.get("published_at"))


# ---------------------------------------------------------------------------
# The driver
# ---------------------------------------------------------------------------


def collect(config: RunConfig, adapter: Any, store: GraphStore, run_dir: Path, fetcher: Any, *,
            profiles: Mapping[str, Any], known: KnownDocuments | None = None, max_pages: int | None = None,
            only_sources: Sequence[str] | None = None, seed_reader: SeedReader | None = None,
            link_list: Sequence[ll.LinkListEntry] | None = None, link_list_path: Path | None = None,
            add_missing: bool = False, primary_extract: ExtractHook = default_extract,
            generation: int | None = None, seed_urls: Sequence[str] | None = None) -> ChangeSet:
    """Collect one generation into the graph and the run folder; see the module docstring.

    ``link_list`` holds entries already read by ``link_list.read_link_list``;
    its figures are measured after collection and fixed before
    ``add_missing`` reads the entries not found. With a ``seed_reader`` (see
    ``SeedReader``) those entries are read by the same seed walk, so no URL is
    requested twice. ``seed_urls`` replaces the Run node's list of seeds.

    In a news run (and when ``only_sources`` is not given), seed outlets and
    outlets that the first pass's documents link to get automatic profiles in
    ``<run>/sources/`` (at most ``collect.max_auto_profiles``), which are
    collected in the same call; outlets refused one get a completeness record
    with the reason. Automatic profiles in ``profiles`` from earlier calls are
    collected as included sources.
    """
    from tracehound.profiles import auto_profile_keys, run_include  # noqa: PLC0415  (profiles imports the CLI)
    run_dir = Path(run_dir)
    collect_dir = run_dir / COLLECT_DIR
    fetcher.archive_budgets = BudgetBook()   # archive budgets belong to this collect call alone (Req 48.9)
    generation = int(generation if generation is not None else fetcher.generation)
    known = known or KnownDocuments()
    profiles = dict(profiles)
    news = getattr(adapter, "domain", None) == DOMAIN_NEWS
    # an empty sources.include in a news run means every outlet registry profile (Requirement 11.2)
    include = run_include(config.sources.include, config.adapter, profiles)
    if news:   # automatic profiles from earlier collect calls belong to the run's sources (Requirement 11.4)
        include += tuple(k for k in auto_profile_keys(profiles, run_dir)
                         if k not in include and profiles[k].adapter == config.adapter)
    keys = sorted(set(only_sources)) if only_sources else sorted(include)
    for key in keys:
        if key not in include:
            raise UsageError(f"--source: {key!r} is not in sources.include", code="usage.source", field="source")
        if key not in profiles:
            raise UsageError(f"--source: no valid source profile named {key!r}", code="usage.source",
                             field="source")
    settings = config.collect if max_pages is None else dataclasses.replace(config.collect,
                                                                            max_pages_per_source=max_pages)
    auto = _AutoProfiles(profiles, run_dir, fetcher,
                         settings.max_auto_profiles if news and not only_sources else 0,
                         skip=tuple(config.primary.domains))

    # -- seed outlets without a profile get an automatic one before discovery (Requirement 11.5) ------
    seeds = list(seed_urls) if seed_urls is not None else list(getattr(seed_reader, "urls", ()) or ())
    if seed_reader is not None and seeds:
        built = auto.build([("", seeds)])
        keys, include = sorted({*keys, *built}), (*include, *built)
    config = dataclasses.replace(config, sources=dataclasses.replace(config.sources, include=include))

    candidates: list[dict[str, Any]] = []
    unreadable_rows: list[dict[str, Any]] = []
    published: list[dict[str, Any]] = []
    budget_hit = False

    # -- seeds and the upstream walk ---------------------------------------------
    walk = _WalkOutput()
    seed_items: list[_Item] = []
    seed_capped = False
    seed_counts = {"seed_listed": 0, "seed_read": 0, "seed_unreadable": 0}
    if seed_reader is not None:
        seed_docs, seed_pages, seed_capped = seed_reader(config=config, fetcher=fetcher, profiles=profiles,
                                                         known=known, generation=generation)
        seed_items = walk.add(SEED_SCOPE, seed_docs, seed_pages, generation, config, candidates)
    discover_known = _effective_known(known, (i.doc.canonical_url for i in seed_items))

    # -- discovery and reading, one worker per profile -------------------------
    def work(key: str) -> tuple[Any, list[tuple[Any, Any]]]:
        profile = profiles[key]
        found = adapter.discover(profile, config.window, config.subject, settings, config.relevance,
                                 config.adapter_settings, fetcher, discover_known)
        return found, [(c, adapter.read(c, profile, config.window, fetcher)) for c in found.candidates]

    results: dict[str, tuple[Any, list[tuple[Any, Any]]]] = {}

    def run_all(run_keys: Sequence[str]) -> None:
        if run_keys:
            with ThreadPoolExecutor(max_workers=max(1, min(settings.max_hosts_in_parallel, len(run_keys)))) as pool:
                futures = {key: pool.submit(work, key) for key in run_keys}
                results.update({key: futures[key].result() for key in run_keys})

    run_all(keys)

    # -- outlets the documents link to get automatic profiles, read in this generation (Requirement 11.4) --
    if auto.left > 0:
        linking = [(i.doc.canonical_url, _hrefs(i.doc)) for i in seed_items]
        for key in keys:
            for _, result in results[key][1]:
                if isinstance(result, Unreadable):
                    continue
                day = _day(result.date)
                if (day is None or config.window.contains(day)) and relevance(result, config.subject,
                                                                              config.relevance).relevant:
                    linking.append((result.canonical_url, _hrefs(result)))
        built = auto.build(linking)
        if built:
            include = (*include, *built)
            config = dataclasses.replace(config, sources=dataclasses.replace(config.sources, include=include))
            run_all(built)
            keys = sorted({*keys, *built})

    scopes = set(keys) | {SEED_SCOPE, LINK_LIST_SCOPE}
    old_candidates = [r for r in read_jsonl(collect_dir / "candidates.jsonl") if not _replaced(r, generation, scopes)]
    old_extracted = [r for r in read_jsonl(collect_dir / "extracted.jsonl") if not _replaced(r, generation, scopes)]
    old_signatures = [r for r in read_jsonl(collect_dir / "signatures.jsonl") if not _replaced(r, generation, scopes)]
    old_copies = [r for r in read_jsonl(collect_dir / "copies.jsonl") if not _replaced(r, generation, scopes)]
    records_before = load_records(collect_dir)

    # -- per profile: unreadable, window and relevance -------------------------
    completeness: dict[str, Completeness] = {}
    items: list[_Item] = []
    left_out: list[_Item] = []
    for key in keys:
        found, reads = results[key]
        profile = profiles[key]
        rec = Completeness(
            source=key, skipped_window=int(found.skipped_window), skipped_prefilter=int(found.skipped_prefilter),
            skipped_cap=int(found.skipped_cap), skipped_known=int(found.skipped_known),
            methods=[MethodReport(**method_dict(m)) for m in found.methods],
            access_status=profile.access.status, access_note=profile.access.note,
            archive_fallback=bool(config.collect.archive_fallback))
        rec.listed = (rec.skipped_window + rec.skipped_prefilter + rec.skipped_cap + rec.skipped_known
                      + len(reads))
        completeness[key] = rec
        for candidate, result in reads:
            rec.attempted += 1
            record = _candidate_record(generation, key, candidate)
            candidates.append(record)
            if isinstance(result, Unreadable):
                reason = str(result.reason)
                rec.unreadable[reason] = rec.unreadable.get(reason, 0) + 1
                rec.archive_missed += int(bool(result.archive_missed))
                budget_hit |= reason == "budget"
                record["outcome"] = f"unreadable:{reason}"
                unreadable_rows.append(_unreadable_row(candidate, reason, generation, key,
                                                       getattr(candidate, "found_by", None) or "listing"))
                continue
            rec.extracted += 1
            doc = result
            record["document_id"] = doc.id
            day = _day(doc.date)
            if day is not None and not config.window.contains(day):
                rec.skipped_window += 1
                rec.skipped_window_after_extraction += 1
                record["outcome"] = "skipped_window"
                left_out.append(_Item(key, key, doc, record, outcome="skipped_window"))
                continue
            judged = relevance(doc, config.subject, config.relevance)
            if not judged.relevant:
                rec.not_relevant += 1
                record["outcome"] = "not_relevant"
                left_out.append(_Item(key, key, doc, record, judged.mentions, outcome="not_relevant"))
                continue
            items.append(_Item(key, key, doc, record, judged.mentions))
    for key, refusal in sorted(auto.refused.items()):   # outlets no automatic profile was built for
        completeness[key] = _refused_record(refusal, config)

    # -- copy collapse across every profile ------------------------------------
    existing = [_signature(r) for r in sorted(old_signatures, key=lambda r: (r["id"], r["generation"]))]
    rules = adapter.dedup_rules()
    _decide(seed_items + items, rules, existing)
    first_pass = [i for i in seed_items + items if i.outcome == "kept"]

    # -- link list: figures fixed before any entry is added --------------------
    measured: list[ll.LinkListEntry] = []
    recall_rows: list[ll.Recall] = []
    link_items: list[_Item] = []
    if link_list is not None:
        known_urls, found_by_url = _known_urls(old_extracted, old_copies, seed_items + items)
        measured, recall_rows = ll.measure_recall(
            link_list, KnownDocuments(canonical_urls=frozenset(known_urls), found_by_url=found_by_url),
            old_candidates + candidates)
        if add_missing and seed_reader is not None:
            measured, link_items, capped = _add_missing_walk(measured, seed_reader, walk, profiles, config,
                                                             fetcher, known, generation, candidates)
            seed_capped |= capped
        elif add_missing:
            measured, link_items = _add_missing(measured, adapter, profiles, config, fetcher, generation,
                                                candidates, unreadable_rows, left_out)
        if add_missing:
            first_sigs = [signature_of(i.doc, [c.doc.canonical_url for c in seed_items + items
                                               if c.outcome == "copy" and c.kept == i.doc.id])
                          for i in first_pass]
            _decide(link_items, rules, existing + first_sigs)

    every = seed_items + items + link_items
    for item in every:
        item.record["outcome"] = "copy" if item.outcome == "copy" else "kept"
        if item.outcome == "kept":
            item.record["document_id"] = item.doc.id

    # -- copies, counts and document rows --------------------------------------
    new_copies = [{"generation": generation, "scope": i.scope, "url": i.doc.url,
                   "canonical_url": i.doc.canonical_url, "source": i.profile or i.doc.source,
                   "found_by": i.doc.found_by, "kept": i.kept, "rule": i.rule, "published_at": i.doc.published_at}
                  for i in every if i.outcome == "copy"]
    all_copies = old_copies + new_copies
    copies_of: dict[str, list[dict[str, Any]]] = {}
    for c in sorted(all_copies, key=lambda c: (c["kept"], c["canonical_url"], str(c.get("source")))):
        copies_of.setdefault(c["kept"], []).append(c)

    kept_items = {i.doc.id: i for i in every if i.outcome == "kept"}
    for item in items:
        rec = completeness[item.profile]
        if item.outcome == "copy":
            rec.copies += 1
            continue
        if item.doc.text_status == "full":
            rec.read_full += 1
        else:
            rec.read_partial += 1
        rec.read_archived += int(item.doc.access == "archived")
        rec.undated += int(_day(item.doc.date) is None)
        rec.estimated_dates += int(bool(item.doc.date_estimated))
        rec.found_by[item.doc.found_by] = rec.found_by.get(item.doc.found_by, 0) + 1
    budget_hit |= walk.count(completeness, seed_counts)
    for rec in completeness.values():
        rec.check()

    doc_rows: list[dict[str, Any]] = []
    text_rows: list[dict[str, Any]] = []
    # Text is written only for documents added or changed in this call: a document whose text extracted.jsonl
    # already holds from an earlier collect is in the graph already (the graph is written before the files).
    written_texts = {str(r["id"]): _text_row(str(r["id"]), r.get("text"))["text"]
                     for r in read_jsonl(collect_dir / "extracted.jsonl") if r.get("outcome") == "kept"}
    for did in sorted(kept_items):
        item = kept_items[did]
        data = _plain(item.doc)
        doc_rows.append(_kept_row(data, copies_of.get(did, []), generation, config, item.mentions))
        row = _text_row(did, item.doc.text)
        if written_texts.get(did) != row["text"]:
            text_rows.append(row)
    stored_kept = {r["id"]: r for r in sorted(old_extracted, key=lambda r: (r["generation"], str(r.get("scope"))))
                   if r.get("outcome") == "kept"}
    copy_updates: dict[str, tuple[str, ...]] = {}
    for did in sorted({c["kept"] for c in new_copies} - set(kept_items)):
        copy_updates[did] = tuple(sorted({c["canonical_url"] for c in new_copies if c["kept"] == did}))
        data = stored_kept.get(did)
        if data is not None:
            doc_rows.append(_kept_row(data, copies_of.get(did, []), int(data["generation"]), config,
                                      data.get("mentions")))
    collected_ids = set(kept_items) | set(stored_kept) | {r["id"] for r in walk.rows}
    unreadable_rows = sorted({r["id"]: r for r in unreadable_rows if r["id"] not in collected_ids}.values(),
                             key=lambda r: r["id"])

    primary_docs = [p for p in collect_primary(config, fetcher, generation, extract=primary_extract)
                    if p.id not in collected_ids]

    # -- sources and PUBLISHED --------------------------------------------------
    source_rows: dict[str, dict[str, Any]] = {}
    for key in sorted(include):
        profile = profiles.get(key)
        if profile is not None:
            source_rows[key] = source_row({"key": key, "name": profile.name, "region": profile.region,
                                           "kind": profile.kind, "in_corpus": True,
                                           "access_status": profile.access.status,
                                           "access_note": profile.access.note})
    for key, refusal in sorted(auto.refused.items()):
        source_rows[key] = source_row({"key": key, "name": refusal.domain, "region": None, "kind": AUTO_KIND,
                                       "in_corpus": True, "access_status": REFUSED_STATUS,
                                       "access_note": _refused_note(refusal)})
    for did in sorted(kept_items):
        doc = kept_items[did].doc
        if kept_items[did].scope in (SEED_SCOPE, LINK_LIST_SCOPE) and kept_items[did].profile is None:
            row = _site_source(doc.source, doc.canonical_url, in_corpus=True)
        else:
            profile = profiles.get(kept_items[did].profile or doc.profile) or profiles.get(doc.source)
            row = (source_row(adapter.source_for(doc, profile)) if profile is not None
                   else source_row({"key": doc.source, "name": doc.source, "in_corpus": False}))
        source_rows.setdefault(row["key"], row)
        published.append({"source_key": row["key"], "document_id": did})
    for row in walk.sources:
        stored = source_rows.get(row["key"])
        if stored is None or (row.get("in_corpus") and not stored.get("in_corpus")):
            source_rows[row["key"]] = row
    published.extend(walk.published)
    for row in unreadable_rows:
        if row["profile"] in source_rows:
            published.append({"source_key": row["profile"], "document_id": row["id"]})
    for p in primary_docs:
        source_rows.setdefault(p.source["key"], p.source)
        published.append(p.published)

    # -- graph writes, all on this thread ---------------------------------------
    run_node = store.read("run_info")[0]
    partial = (budget_hit or seed_capped or bool(getattr(fetcher, "exhausted_hosts", ()))
               or any(r.skipped_cap > 0 for r in completeness.values()))
    new_ids = tuple(sorted(d for d in kept_items if d not in known.ids))
    upgraded = tuple(sorted(d for d in kept_items if d in known.retry_ids))
    props: dict[str, Any] = {"archive_fallback": bool(config.collect.archive_fallback), **seed_counts,
                             "new_documents": len(new_ids),
                             "documents_archived": sum(int(i.doc.access == "archived") for i in kept_items.values())}
    if link_list is not None and link_list_path is not None:
        props |= ll.run_props(link_list_path, measured, recall_rows)
    if seed_urls is not None:
        props["seed_urls"] = sorted(set(seed_urls))
    with store.transaction():
        store.write("upsert_sources", [source_rows[k] for k in sorted(source_rows)])
        store.write("upsert_documents", unreadable_rows + [p.document for p in primary_docs]
                    + sorted(walk.rows, key=lambda r: r["id"]) + doc_rows)
        store.write("upsert_published", sorted(published, key=lambda r: (r["source_key"], r["document_id"])))
        store.write("upsert_texts", sorted(text_rows, key=lambda r: r["doc_id"]))
        store.write("set_completeness", graph_rows(records_before, generation, completeness))
        store.run("upsert_run", {"id": run_node["id"], "props": props})
        if link_list is not None:
            store.write("set_link_list_recall", ll.source_rows(recall_rows))

    # -- run folder files ----------------------------------------------------------
    new_extracted = [_plain(i.doc) | {"generation": generation, "scope": i.scope, "outcome": i.outcome,
                                      "mentions": i.mentions} for i in every + left_out]
    new_signatures = [_signature_row(signature_of(i.doc, [c["canonical_url"] for c in copies_of.get(i.doc.id, [])]),
                                     generation, i.scope) for i in every if i.outcome == "kept"]
    candidates_all = old_candidates + candidates
    write_jsonl(collect_dir / "candidates.jsonl",
                sorted(candidates_all, key=lambda r: (r["generation"], str(r["canonical_url"]), str(r.get("source")),
                                                      str(r["url"]), str(r.get("scope")))))
    write_jsonl(collect_dir / "extracted.jsonl",
                sorted(old_extracted + new_extracted,
                       key=lambda r: (r["generation"], r["id"], str(r.get("scope")), str(r.get("url")))))
    write_jsonl(collect_dir / "signatures.jsonl",
                sorted(old_signatures + new_signatures, key=lambda r: (r["generation"], r["id"], r["scope"])))
    write_jsonl(collect_dir / "copies.jsonl",
                sorted(all_copies, key=lambda r: (r["generation"], r["canonical_url"], str(r.get("source")),
                                                  r["url"], r["scope"])))
    _write_discovery(collect_dir, generation, completeness)
    save_records(collect_dir, merge_records(records_before, generation, completeness))
    if link_list is not None:
        ll.write_link_list(collect_dir, measured)

    return ChangeSet(generation=generation, new_ids=new_ids, upgraded_ids=upgraded, copy_updates=copy_updates,
                     partial=partial, completeness=completeness, recall=tuple(recall_rows), seed_counts=seed_counts,
                     primary=tuple(p.id for p in primary_docs), auto_profiles=tuple(auto.built),
                     refused_profiles={k: str(r.reason) for k, r in sorted(auto.refused.items())},
                     primary_domains=tuple(sorted(auto.primary)))


def _hrefs(doc: Any) -> list[str]:
    return [link.href if hasattr(link, "href") else str(link) for link in getattr(doc, "links", ()) or ()]


REFUSED_STATUS = "blocked"


def _refused_note(refusal: AutoProfileResult) -> str:
    return f"No source profile was built for {refusal.domain}: {refusal.reason}. {refusal.detail}".strip()


def _refused_record(refusal: AutoProfileResult, config: RunConfig) -> Completeness:
    """The completeness record of an outlet no automatic profile was built for: nothing listed, and why."""
    return Completeness(source=refusal.key,
                        methods=[MethodReport(method="auto_profile", notes=[f"refused: {refusal.reason}",
                                                                            refusal.detail])],
                        access_status=REFUSED_STATUS, access_note=_refused_note(refusal),
                        archive_fallback=bool(config.collect.archive_fallback))


class _AutoProfiles:
    """Builds automatic news profiles into ``<run>/sources/`` and adds them to ``profiles`` (Requirements
    11.3-11.5). At most ``limit`` domains are tried in one collect call; a refused domain is kept in
    ``refused`` by key."""

    def __init__(self, profiles: dict[str, Any], run_dir: Path, fetcher: Any, limit: int, *,
                 skip: Sequence[str] = ()) -> None:
        from tracehound.profiles import AUTO_PROFILES_DIR  # noqa: PLC0415

        self.profiles = profiles
        self.folder = Path(run_dir) / AUTO_PROFILES_DIR
        self.fetcher = fetcher
        self.left = max(0, int(limit))
        self.skip = tuple(skip)
        self.built: list[str] = []
        self.primary: list[str] = []     # linked domains left out as primary sources
        self.refused: dict[str, AutoProfileResult] = {}

    def build(self, documents: Sequence[tuple[str, Sequence[str]]]) -> list[str]:
        """Keys of the profiles built for the domains ``documents`` link to, most linked first."""
        from tracehound.profiles import check_profiles  # noqa: PLC0415

        new: list[str] = []
        if self.left <= 0:
            return new
        domains = [d for p in self.profiles.values() for d in p.domains]
        for domain, _ in linked_domains(documents, domains, self.skip):
            if is_primary_domain(domain, self.skip):   # primary sources get no profile (Requirement 11.3)
                if domain not in self.primary:
                    self.primary.append(domain)
                continue
            if self.left <= 0:
                break
            key = profile_key(domain)
            if key in self.profiles or key in self.refused:
                continue
            self.left -= 1
            result = build_profile(domain, self.fetcher)
            if not result.accepted:
                self.refused[key] = result
                continue
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / f"{key}.toml"
            path.write_text(profile_toml(result.profile or {}), encoding="utf-8", newline="\n")
            check = check_profiles(self.folder).get(key)
            if check is None or check.profile is None:
                problems = "; ".join(str(p) for p in check.problems) if check is not None else "not read back"
                path.unlink(missing_ok=True)
                self.refused[key] = dataclasses.replace(result, profile=None, reason="invalid_profile",
                                                        detail=problems)
                continue
            self.profiles[key] = check.profile
            self.built.append(key)
            new.append(key)
        return new


def _decide(items: Sequence[_Item], rules: Sequence[Any], existing: Sequence[StoredSignature]) -> None:
    """Set each item's outcome to kept or copy; a repeat of a document id is a copy of the first."""
    first: dict[str, _Item] = {}
    repeats: list[_Item] = []
    for item in items:
        if item.doc.id in first:
            repeats.append(item)
        else:
            first[item.doc.id] = item
    decisions, _ = collapse([i.doc for i in first.values()], rules, existing=existing)
    by_id = {d.id: d for d in decisions}
    for did, item in first.items():
        decision = by_id[did]
        if decision.rule is None:
            item.outcome, item.kept, item.rule = "kept", did, None
        else:
            item.outcome, item.kept, item.rule = "copy", decision.kept, decision.rule
    for item in repeats:
        item.outcome, item.kept, item.rule = "copy", by_id[item.doc.id].kept, "canonical_url"


def _known_urls(old_extracted: Sequence[Mapping[str, Any]], old_copies: Sequence[Mapping[str, Any]],
                items: Sequence[_Item]) -> tuple[set[str], dict[str, str]]:
    """Canonical URLs of collected documents and collapsed copies, and how each was found."""
    urls: set[str] = set()
    found_by: dict[str, str] = {}
    for row in old_extracted:
        if row.get("outcome") == "kept":
            urls.add(row["canonical_url"])
            found_by.setdefault(row["canonical_url"], str(row.get("found_by")))
    for row in old_copies:
        urls.add(row["canonical_url"])
        found_by.setdefault(row["canonical_url"], str(row.get("found_by")))
    for item in items:
        if item.outcome in ("kept", "copy"):
            urls.add(item.doc.canonical_url)
            found_by.setdefault(item.doc.canonical_url, str(item.doc.found_by))
    return urls, found_by


def _add_missing(entries: Sequence[ll.LinkListEntry], adapter: Any, profiles: Mapping[str, Any], config: RunConfig,
                 fetcher: Any, generation: int, candidates: list[dict[str, Any]],
                 unreadable_rows: list[dict[str, Any]],
                 left_out: list[_Item]) -> tuple[list[ll.LinkListEntry], list[_Item]]:
    """Read every not-found entry as a link-list document; the recall figures stay as measured."""
    out: list[ll.LinkListEntry] = []
    items: list[_Item] = []
    for entry in entries:
        if entry.outcome != "not_found" or entry.profile is None or entry.canonical_url is None:
            out.append(entry)
            continue
        profile = profiles[entry.profile]
        candidate = Candidate(source=entry.profile, url=entry.url, canonical_url=entry.canonical_url,
                              listed_date=entry.listed_date, listed_title=None, method=LINK_LIST_SCOPE,
                              listing_url=None, payload_path=None, found_by=LINK_LIST_SCOPE)
        record = _candidate_record(generation, LINK_LIST_SCOPE, candidate)
        candidates.append(record)
        result = adapter.read(candidate, profile, config.window, fetcher)
        if isinstance(result, Unreadable):
            record["outcome"] = f"unreadable:{result.reason}"
            unreadable_rows.append(_unreadable_row(candidate, str(result.reason), generation, entry.profile,
                                                   LINK_LIST_SCOPE))
        else:
            doc = result if result.found_by == LINK_LIST_SCOPE else dataclasses.replace(result, found_by=LINK_LIST_SCOPE)
            day = _day(doc.date)
            if day is not None and not config.window.contains(day):
                record["outcome"] = "skipped_window"
                left_out.append(_Item(LINK_LIST_SCOPE, entry.profile, doc, record, outcome="skipped_window"))
            else:
                items.append(_Item(LINK_LIST_SCOPE, entry.profile, doc, record,
                                   count_mentions(f"{doc.headline}\n{doc.text}", config.subject)))
        out.append(dataclasses.replace(entry, detail="added" if record["outcome"] is None else
                                       f"added: {record['outcome']}"))
    return out, items


def _site_source(key: str, url: str, *, in_corpus: bool) -> dict[str, Any]:
    """A run-local site source ``site_<host>`` for a seed or upstream page outside every included profile."""
    return source_row({"key": key, "name": host_of(url), "region": None, "kind": SITE_KIND,
                       "in_corpus": in_corpus})


@dataclass
class _WalkOutput:
    """Pages and documents from the seed walk (Requirements 46.1-46.7, 10.6, 8.4).

    Seed and profile-owned upstream documents become items that go through
    copy collapse like any other; primary and reference documents become
    Document rows directly, not counted. Pages the walk could not read get no
    Document.
    """

    pages: list[tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=list)   # (page, candidate row)
    items: dict[tuple[str, str], _Item] = field(default_factory=dict)                  # (scope, id) -> item
    rows: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    published: list[dict[str, Any]] = field(default_factory=list)

    def add(self, scope: str, docs: Sequence[Any], pages: Sequence[Mapping[str, Any]], generation: int,
            config: RunConfig, candidates: list[dict[str, Any]]) -> list[_Item]:
        by_id: dict[str, dict[str, Any]] = {}
        for page in pages:
            page = dict(page)
            record = {"generation": generation, "scope": scope, "source": page.get("source"), "url": page["url"],
                      "canonical_url": page["canonical_url"],
                      "method": SEED_SCOPE if page.get("depth", 0) == 0 else "upstream", "listing_url": None,
                      "listed_date": None, "listed_title": None, "found_by": page.get("found_by"),
                      "access": page.get("access") or "direct",
                      "outcome": None if page.get("outcome") == "read" else page.get("outcome"),
                      "document_id": page.get("document_id") or doc_id(page["canonical_url"]),
                      "depth": page.get("depth", 0), "role": page.get("role")}
            candidates.append(record)
            self.pages.append((page, record))
            if page.get("document_id"):
                by_id[page["document_id"]] = record
        out: list[_Item] = []
        for doc in docs:
            record = by_id[doc.id]
            role = record["role"]
            page = next(p for p, r in self.pages if r is record)
            if role in ("seed", "upstream"):
                item = _Item(scope, page.get("owner"), doc, record,
                             relevance(doc, config.subject, config.relevance).mentions)
                self.items[(scope, doc.id)] = item
                out.append(item)
                continue
            if role == "primary":
                source = primary_source_for(host_of(doc.canonical_url), config)
                status, record["outcome"] = "ok", "kept"
            else:
                source = _site_source(doc.source, doc.canonical_url, in_corpus=False)
                status, record["outcome"] = "reference", "reference"
            self.rows.append(document_row(
                id=doc.id, status=status, counted=False, type=doc.type, reason=None, url=doc.url,
                canonical_url=doc.canonical_url, external_ids=[], date=doc.date, published_at=doc.published_at,
                date_estimated=bool(doc.date_estimated), headline=doc.headline,
                headline_rebuilt=bool(doc.headline_rebuilt), found_by=doc.found_by, access=doc.access,
                generation=generation, copies=0, copy_sources=[], copy_urls=[]))
            self.sources.append(source)
            self.published.append({"source_key": source["key"], "document_id": doc.id})
        return out

    def count(self, completeness: Mapping[str, Completeness], seed_counts: dict[str, int]) -> bool:
        """Count every walk page in its profile's completeness record, or in the run-level seed record when
        it lies outside the profiles collected; returns whether a fetch budget ran out."""
        budget = False
        for page, record in self.pages:
            outcome = str(page.get("outcome") or "")
            budget |= outcome == "missing:budget"
            rec = completeness.get(page.get("owner") or "")
            if rec is None:
                seed_counts["seed_listed"] += 1
                seed_counts["seed_read"] += int(outcome == "read")
                seed_counts["seed_unreadable"] += int(outcome.startswith("missing:"))
                continue
            rec.listed += 1
            if outcome == "skipped_cap":
                rec.skipped_cap += 1
                continue
            rec.attempted += 1
            if outcome.startswith("missing:"):
                reason = outcome.split(":", 1)[1]
                rec.unreadable[reason] = rec.unreadable.get(reason, 0) + 1
                continue
            rec.extracted += 1
            item = self.items[(record["scope"], record["document_id"])]
            if item.outcome == "copy":
                rec.copies += 1
                continue
            doc = item.doc
            if doc.text_status == "full":
                rec.read_full += 1
            else:
                rec.read_partial += 1
            rec.read_archived += int(doc.access == "archived")
            rec.undated += int(_day(doc.date) is None)
            rec.estimated_dates += int(bool(doc.date_estimated))
            rec.found_by[doc.found_by] = rec.found_by.get(doc.found_by, 0) + 1
        return budget


def _add_missing_walk(entries: Sequence[ll.LinkListEntry], seed_reader: SeedReader, walk: _WalkOutput,
                      profiles: Mapping[str, Any], config: RunConfig, fetcher: Any, known: KnownDocuments,
                      generation: int, candidates: list[dict[str, Any]]
                      ) -> tuple[list[ll.LinkListEntry], list[_Item], bool]:
    """Read every not-found entry through the seed walk (found by ``link_list``, upstream pages followed);
    the recall figures stay as measured."""
    urls = [e.canonical_url for e in entries
            if e.outcome == "not_found" and e.profile is not None and e.canonical_url is not None]
    if not urls:
        return list(entries), [], False
    docs, pages, capped = seed_reader(config=config, fetcher=fetcher, profiles=profiles, known=known,
                                      generation=generation, link_list_urls=urls)
    items = walk.add(LINK_LIST_SCOPE, docs, pages, generation, config, candidates)
    first = {p["canonical_url"]: p for p in pages if p.get("depth", 0) == 0}
    out: list[ll.LinkListEntry] = []
    for entry in entries:
        if entry.outcome != "not_found" or entry.canonical_url not in urls:
            out.append(entry)
            continue
        outcome = str(first.get(entry.canonical_url, {}).get("outcome") or "read")
        out.append(dataclasses.replace(entry, detail="added" if outcome == "read" else f"added: {outcome}"))
    return out, items, capped


def write_seeds(collect_dir: Path, generation: int, outcomes: Sequence[Any], cap_reached: bool) -> None:
    """``collect/seeds.json``: per generation, every seed with its outcome and its missing upstream pages."""
    path = Path(collect_dir) / "seeds.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    data[str(generation)] = {"cap_reached": bool(cap_reached),
                             "seeds": [o.as_dict() if hasattr(o, "as_dict") else _plain(o) for o in outcomes]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def _seed_reader_for(adapter: Any, urls: Sequence[str]) -> Any:
    """The adapter's seed reader for these URLs, or ``None`` when the adapter reads no seeds.

    An adapter that reads seeds offers ``seed_reader(urls)``, which returns the
    ``SeedReader`` callable for those URLs.
    """
    factory = getattr(adapter, "seed_reader", None)
    return factory(tuple(urls)) if callable(factory) else None


def _write_discovery(collect_dir: Path, generation: int, completeness: Mapping[str, Completeness]) -> None:
    path = collect_dir / "discovery.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    by_profile = data.setdefault(str(generation), {})
    for key in sorted(completeness):
        by_profile[key] = [method_dict(m) for m in completeness[key].methods]
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# The `collect` subcommand
# ---------------------------------------------------------------------------


def _totals(completeness: Mapping[str, Completeness]) -> dict[str, Any]:
    totals = dict.fromkeys(COUNT_FIELDS, 0)
    reasons: dict[str, int] = {}
    for rec in completeness.values():
        for name, value in rec.counts().items():
            totals[name] += value
        for reason, n in rec.unreadable.items():
            reasons[reason] = reasons.get(reason, 0) + n
    return totals | {"unreadable": dict(sorted(reasons.items()))}


# Unreadable reasons worth another try in a later generation: transient failures, and HTTP errors (a 5xx, or a
# page that may have become readable). Access controls (robots, login, paywall, bot check) are never retried.
_TRANSIENT = re.compile(r"^(timeout|network|budget|http_error)\b")


def known_from_graph(store: Any) -> KnownDocuments:
    """The documents already in the graph, for a later generation's collect (Requirements 8.6, 32.2).

    Unreadable documents whose reason was transient (a timeout, a network
    error, a 5xx) are retried; every other document is skipped. Access
    controls (robots, 401/403, paywall, login, bot check) are never retried.
    """
    ids: set[str] = set()
    urls: set[str] = set()
    retry: set[str] = set()
    for row in store.read("document_keys"):
        ids.add(str(row["id"]))
        if row.get("canonical_url"):
            urls.add(str(row["canonical_url"]))
        urls.update(str(u) for u in row.get("copy_urls") or [])
        if row.get("status") == "unreadable" and _TRANSIENT.search(str(row.get("reason") or "")):
            retry.add(str(row["id"]))
    return KnownDocuments(ids=frozenset(ids), canonical_urls=frozenset(urls), retry_ids=frozenset(retry))


def _collect_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound collect <run>`` (Requirements 8.1-8.10, 12.1-12.8, 43.1-43.7)."""
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.profiles import AUTO_PROFILES_DIR, REGISTRY_ADAPTER, REGISTRY_DIR, load_run_profiles, \
        run_include  # noqa: PLC0415
    from tracehound.runs import CONFIG_NAME, StageOutcome, check_run_name, generation_entry, read_manifest, \
        run_stage, write_manifest  # noqa: PLC0415

    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    config = load_run_config(run_dir / CONFIG_NAME)
    adapter = get_adapter(config.adapter)
    if args.max_pages is not None and args.max_pages < 0:
        raise UsageError("--max-pages must be a whole number of at least 0", code="usage.arguments",
                         field="max_pages")
    for key in args.source:
        if key not in config.sources.include and not (run_dir / AUTO_PROFILES_DIR / f"{key}.toml").is_file() \
                and not (not config.sources.include and config.adapter == REGISTRY_ADAPTER
                         and (REGISTRY_DIR / f"{key}.toml").is_file()):
            raise UsageError(f"--source: {key!r} is not in sources.include", code="usage.source", field="source")
    path = Path(args.link_list).resolve() if args.link_list is not None else config.link_list.path
    add_missing = bool(args.add_missing or config.link_list.add_missing)
    if add_missing and path is None:
        raise UsageError("--add-missing needs a link list (--link-list or link_list.path)",
                         code="usage.link_list", field="link_list")
    extra_seeds = [check_seed_url(u, "--seed") for u in args.seed]
    seed_urls = [*config.seeds.urls, *extra_seeds]

    def body(sctx: Any) -> Any:
        nonlocal config
        profiles = load_run_profiles(sctx.sources_dir, run_dir)
        included = {k: profiles[k] for k in run_include(config.sources.include, config.adapter, profiles)
                    if k in profiles}
        entries = (ll.read_link_list(path, included, config.window, max_bytes=config.collect.max_listing_bytes)
                   if path is not None else None)
        if args.archive_fallback and not config.collect.archive_fallback:
            config = dataclasses.replace(config, collect=dataclasses.replace(config.collect, archive_fallback=True))
            write_run_config(config, run_dir / CONFIG_NAME)
        fetcher = Fetcher(config.collect, run_dir / CACHE_DIR, sctx.generation, offline=args.offline)
        reader = (_seed_reader_for(sctx.adapter, seed_urls)
                  if seed_urls or (add_missing and entries is not None) else None)
        known = known_from_graph(sctx.store) if sctx.generation > 1 else None
        change = collect(config, sctx.adapter, sctx.store, run_dir, fetcher, profiles=profiles, known=known,
                         max_pages=args.max_pages, only_sources=args.source or None, link_list=entries,
                         link_list_path=path, add_missing=add_missing, generation=sctx.generation,
                         seed_reader=reader, seed_urls=seed_urls if reader is not None else None)
        if reader is not None:
            write_seeds(run_dir / COLLECT_DIR, sctx.generation, reader.outcomes(), reader.cap_reached)
        result = {
            "sources": {k: change.completeness[k].counts() | {"unreadable": dict(sorted(
                change.completeness[k].unreadable.items()))} for k in sorted(change.completeness)},
            "totals": _totals(change.completeness),
            "new_documents": len(change.new_ids), "primary_documents": len(change.primary),
            "partial": change.partial, "archive_fallback": config.collect.archive_fallback,
            "auto_profiles": list(change.auto_profiles), "refused_profiles": dict(change.refused_profiles),
            "primary_domains": list(change.primary_domains),
            **change.seed_counts,
        }
        if entries is not None:
            result["link_list"] = [dataclasses.asdict(r) for r in change.recall]
        return StageOutcome(result=result, exit_code=ExitCode.PARTIAL if change.partial else ExitCode.OK)

    outcome = run_stage("collect", run_dir, adapter, body, reads_profiles=True)
    if outcome.exit_code in (ExitCode.OK, ExitCode.PARTIAL) and outcome.generation is not None:
        manifest = read_manifest(run_dir)
        generation_entry(manifest, outcome.generation)["fetch_policy"] = {
            "archive_fallback": bool(config.collect.archive_fallback)}
        write_manifest(run_dir, manifest)
    if outcome.text is None:
        totals = outcome.result.get("totals")
        if totals:
            outcome.text = (f"collect: {totals['listed']} listed, {totals['attempted']} attempted, "
                            f"{totals['read_full']} read in full, {totals['read_partial']} read in part, "
                            f"{totals['unreadable_total']} unreadable, {totals['copies']} copies")
    return outcome


def _configure_collect(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--offline", action="store_true", default=False,
                        help="read only from the run's cache; nothing is requested")
    parser.add_argument("--source", action="append", default=[], metavar="KEY",
                        help="collect only this included source (repeatable)")
    parser.add_argument("--max-pages", type=int, default=None, metavar="N",
                        help="read at most N documents per source (collect.max_pages_per_source)")
    parser.add_argument("--link-list", default=None, metavar="PATH",
                        help="measure recall against this list of URLs (.csv with a url column, or one URL per line)")
    parser.add_argument("--add-missing", action="store_true", default=False,
                        help="after recall is measured, read the link-list URLs that were not found")
    parser.add_argument("--archive-fallback", action="store_true", default=False,
                        help="read failed, robots-allowed pages from the Internet Archive (recorded in run.toml)")
    parser.add_argument("--seed", action="append", default=[], metavar="URL",
                        help="also read this document URL and walk upstream from it (repeatable)")


register(Command(name="collect", help="discover, read and collapse documents for each included source",
                 configure=_configure_collect, handler=_collect_handler))


__all__ = ["COLLECT_DIR", "ChangeSet", "SeedReader", "collect", "read_jsonl", "write_jsonl", "write_seeds"]
