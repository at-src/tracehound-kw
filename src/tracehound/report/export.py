"""Export a run's graph to ``report.json`` and ``graph.json`` (Requirements 6.8, 11.7, 13.6, 13.7, 26.x,
27.1-27.11, 39.x, 41.4, 42.3, 42.5, 48.10, 49.15, 49.16).

The ``.rl`` graph is the single source of truth; the report files are read
from it through saved queries only, with the store opened read-only.

``report.json`` (schema version 3) holds:

- ``run``: the run's identity, adapter nouns, topic in the user's wording,
  subject, window, event date, versions, the SHA-256 of the ``.rl`` file,
  the analyses that ran, the archive fallback setting, seeds and statements;
- ``findings``: the headline findings chosen by ``report/findings.py``;
- ``sections``: one object per section in ``REPORT_SECTIONS`` that applies,
  each with its title, query, parameters, base and rows, and the other
  queries it shows under ``parts``; ``section_order`` keeps their order;
- ``graph_view``: the precomputed graph view (``None`` until a layout is
  added through ``build_graph_view``);
- ``limits``: every limit entry, each with a ``status`` of measured, not
  measured, did not apply or none recorded, so no entry is left out;
- ``related``: per counted document, the counted documents citing the same
  documents or sources (``shared_references``) and the documents cited
  together with it (``co_cited``), five of each at most;
- ``reliance``, only when reference citations were looked up for a purpose:
  per counted document, its reach and upstream along all citations and along
  reliance citations only (purpose methodology or result), from ``reach``,
  ``reliance_reach``, ``upstream`` and ``reliance_upstream``; the limits then
  also hold ``citation_purpose`` from ``purpose_counts``.

``graph.json`` holds every node and relationship from ``graph_nodes`` and
``graph_relationships``, which leave out ``Text`` and ``Sentence`` nodes, so
no full text or subject sentence leaves the run folder.

Both files are written with sorted keys and no timestamps beyond those stored
in the graph, so the same graph file gives byte-identical files.
``--excerpts N`` writes ``report.excerpts.json`` and ``graph.excerpts.json``
too, with every summary and quote cut to N words and no reader paths; the
normal files are unchanged by it.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tracehound.analyse import stats
from tracehound.analyse.registry import ANALYSES, skip_reason
from tracehound.cli import Command, CommandResult, Context, register
from tracehound.collect.excerpts import trim_words
from tracehound.config import ReportSettings
from tracehound.errors import ExitCode, UsageError
from tracehound.graph.interface import GraphStore
from tracehound.report import findings as fnd
from tracehound.report import layout

if TYPE_CHECKING:
    from tracehound.adapters.base import Nouns, SourceAdapter

SCHEMA_VERSION = 3
NO_LIMIT = stats.NO_LIMIT
REPORT_FILE = "report.json"
GRAPH_FILE = "graph.json"
REPORT_EXCERPTS_FILE = "report.excerpts.json"
GRAPH_EXCERPTS_FILE = "graph.excerpts.json"
DEFAULT_OUT = "report"
ARTICLES_DIR = "articles"
READABLE = frozenset({"full", "partial"})
EXPORT_ANALYSES = ("timeline", "event", "region", "findings")

Row = dict[str, Any]


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PartSpec:
    """One query shown in a section: its key, query name, parameter names, base column and the analyses it
    needs besides those the registry lists for its key."""

    key: str
    query: str
    params: tuple[str, ...] = ("limit",)
    base: str | None = None
    requires: tuple[str, ...] = ()


@dataclass(frozen=True)
class SectionSpec:
    """One report section (Requirement 27.2).

    ``query``, ``params`` and ``base`` describe its main query; ``parts`` the
    other queries it shows. A section appears only when the analyses in
    ``requires`` ran and its condition holds (an event date, configured
    statements, at least two regions). The first of its queries whose
    analyses ran becomes the section's main query; when none ran, the section
    is left out. Parameter names are filled from the run: ``limit`` (no
    limit), ``event`` (the event date) and ``min_n`` (``report.min_n``).
    """

    key: str
    title: str
    query: str
    params: tuple[str, ...] = ("limit",)
    base: str | None = None
    requires: tuple[str, ...] = ()
    needs_event: bool = False
    needs_statements: bool = False
    needs_regions: bool = False
    query_requires: tuple[str, ...] = ()
    parts: tuple[PartSpec, ...] = ()

    def all_parts(self) -> tuple[PartSpec, ...]:
        main = PartSpec(self.key if self.key == self.query else self.query, self.query, self.params, self.base,
                        self.query_requires)
        return (main, *self.parts)


REPORT_SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec("covers", 'What the run covers for "{topic}"', "run_summary", (), "documents"),
    SectionSpec("citation_graph", "How the {documents_noun} cite each other", "citation_edges",
                requires=("citations",)),
    SectionSpec("first_reporter", "Who reported each claim first", "first_reporter", base="carriers",
                requires=("claims",),
                parts=(PartSpec("claim_spread", "claim_spread", base="documents_total"),)),
    SectionSpec("origin", "Where each claim came from", "origin", requires=("claims",)),
    SectionSpec("reach", "How many other {documents_noun} reach each {document_noun} along citations", "reach",
                base="others", requires=("citations",),
                parts=(PartSpec("claim_reach", "claim_reach", requires=("claims",)),)),
    SectionSpec("ranking", "Which {sources_noun} the citation graph ranks highest", "source_ranking", base="documents",
                requires=("rank",),
                parts=(PartSpec("source_citation_share", "source_citation_share", base="counted",
                                requires=("citations",)),)),
    SectionSpec("coverage", "How the {documents_noun} covered the subject", "tone_by_source", base="rated",
                parts=(PartSpec("claim_framing", "claim_framing", base="base"),
                       PartSpec("claim_framing_totals", "claim_framing_totals", base="base",
                                requires=("language",)),
                       PartSpec("loaded_words", "loaded_words", base="documents"),
                       PartSpec("unnamed_sources", "unnamed_sources", base="documents"))),
    SectionSpec("later_statements", "Mentions of later statements", "later_statements", base="base",
                requires=("statements",), needs_statements=True,
                parts=(PartSpec("statement_mentions", "statement_mentions", base="base"),
                       PartSpec("later_statements_by_source", "later_statements_by_source", base="base"))),
    SectionSpec("event_split", "Coverage before and after {event_date}", "event_split", ("event", "limit"),
                "documents", requires=("event",), needs_event=True),
    SectionSpec("regions", "Coverage by region", "region_compare", base="documents", requires=("region",),
                needs_regions=True,
                parts=(PartSpec("timeline_region", "timeline_region", base="documents"),
                       PartSpec("region_unknown_sources", "region_unknown_sources", base="documents"),
                       PartSpec("region_tone_difference", "region_tone_difference", ("min_n", "limit"),
                                "rated_a", ("tone",)),
                       PartSpec("region_framing_difference", "region_framing_difference", ("min_n", "limit"),
                                "edges_a", ("language",)))),
    SectionSpec("timeline", "{documents_noun} per day", "timeline_daily", base="documents"),
    SectionSpec("sources", "Coverage figures per {source_noun}", "source_table", base="documents"),
    SectionSpec("documents", "Every {document_noun} in the run", "documents_list", base=None),
    SectionSpec("limits", "What could not be read and other limits", "completeness", base="found",
                parts=(PartSpec("completeness_totals", "completeness_totals", (), "found"),
                       PartSpec("access_breakdown", "access_breakdown", (), "documents"),
                       PartSpec("link_list_recall", "link_list_recall", (), "in_scope"))),
)


def _registry_requires(key: str) -> tuple[str, ...]:
    """The analyses that list ``key`` among their report sections."""
    return tuple(spec.name for spec in ANALYSES if key in spec.report_sections)


def part_requires(section: SectionSpec, part: PartSpec) -> frozenset[str]:
    """Every analysis a part needs: the section's, the part's own and those the registry lists for its key."""
    return frozenset(section.requires) | frozenset(part.requires) | frozenset(_registry_requires(part.key)) \
        | frozenset(_registry_requires(section.key) if part.query == section.query else ())


def section_parts() -> dict[str, tuple[str, ...]]:
    """Section key -> the keys of its queries, for checking finding rules."""
    return {s.key: tuple(p.key for p in s.all_parts()) for s in REPORT_SECTIONS}


# ---------------------------------------------------------------------------
# Reading the graph
# ---------------------------------------------------------------------------


def _json_value(text: Any, default: Any) -> Any:
    if text is None or text == "":
        return default
    if not isinstance(text, str):
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return default


def _normal(value: Any) -> Any:
    """Rows as plain JSON values, as they read back from the written file."""
    return json.loads(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False))


def read_part(store: GraphStore, query: str, params: Mapping[str, Any]) -> list[Row]:
    """The rows of one saved query; the coverage wrappers in ``analyse/stats.py`` are used where they exist, so
    fields of analyses that did not run are left out the same way everywhere."""
    wrapper = getattr(stats, query, None)
    if callable(wrapper) and set(params) <= {"limit", "event"}:
        return wrapper(store, limit=params["limit"]) if "limit" in params else wrapper(store)
    return store.read(query, dict(params) if params else None)


def effective_analyses(store: GraphStore, run: Mapping[str, Any], stage_analyses: Iterable[str] | None) -> list[str]:
    """The analyses that ran, counting the export stage's own.

    ``stage_analyses`` are the export analyses that apply to the run's adapter;
    ``None`` takes ``analyses_ran`` as stored. ``event`` runs only with an
    event date and ``region`` only when counted documents fall in at least two
    regions (Requirements 6.8, 42.1).
    """
    stored = [str(a) for a in (run.get("analyses_ran") or [])]
    if stage_analyses is None:
        return _registry_order(stored)
    ran = [a for a in stored if a not in EXPORT_ANALYSES]
    for name in stage_analyses:
        if name == "event" and not run.get("event_date"):
            continue
        if name == "region" and not stats.region_compare(store, limit=2):
            continue
        if name not in ran:
            ran.append(name)
    return _registry_order(ran)


def _registry_order(names: Sequence[str]) -> list[str]:
    """``names`` in the order of the analysis registry (unknown names last, in their order), so the report does
    not depend on the order in which stages last ran."""
    rank = {spec.name: i for i, spec in enumerate(ANALYSES)}
    return sorted(dict.fromkeys(names), key=lambda n: rank.get(n, len(rank)))


def _param_values(names: Sequence[str], run: Mapping[str, Any], settings: ReportSettings) -> dict[str, Any]:
    values = {"limit": NO_LIMIT, "event": run.get("event_date"), "min_n": int(settings.min_n)}
    return {name: values[name] for name in names}


def _condition_holds(spec: SectionSpec, store: GraphStore, run: Mapping[str, Any], ran: Sequence[str]) -> bool:
    if spec.needs_event and not run.get("event_date"):
        return False
    if spec.needs_statements and "statements" not in ran:
        return False
    return not (spec.needs_regions and not stats.region_compare(store, limit=2))


def _format_title(template: str, names: Mapping[str, str]) -> str:
    title = template.format(**names)
    return title[:1].upper() + title[1:]


def _names(run_block: Mapping[str, Any]) -> dict[str, str]:
    nouns = run_block["nouns"]
    return {"document_noun": nouns["document"][0], "documents_noun": nouns["document"][1],
            "source_noun": nouns["source"][0], "sources_noun": nouns["source"][1],
            "topic": str(run_block.get("topic") or ""), "event_date": str(run_block.get("event_date") or "")}


def build_sections(store: GraphStore, run: Mapping[str, Any], ran: Sequence[str], settings: ReportSettings,
                   run_block: Mapping[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """The sections that apply, in ``REPORT_SECTIONS`` order, and their objects (Requirements 6.8, 27.2)."""
    names = _names(run_block)
    order: list[str] = []
    sections: dict[str, Any] = {}
    for spec in REPORT_SECTIONS:
        if not set(spec.requires) <= set(ran) or not _condition_holds(spec, store, run, ran):
            continue
        parts = [p for p in spec.all_parts() if part_requires(spec, p) <= set(ran)]
        if not parts:
            continue
        objects = []
        for part in parts:
            params = _param_values(part.params, run, settings)
            rows = _normal(read_part(store, part.query, params))
            objects.append((part, {"query": part.query, "params": params, "base": part.base, "rows": rows}))
        main_part, main = objects[0]
        section = {"title": _format_title(spec.title, names), "part": main_part.key, **main,
                   "parts": {p.key: obj for p, obj in objects[1:]}}
        sections[spec.key] = section
        order.append(spec.key)
    return order, sections


# ---------------------------------------------------------------------------
# Section extras: sensitivity, documents, notes
# ---------------------------------------------------------------------------


def sensitivity(run: Mapping[str, Any]) -> dict[str, Any]:
    """PageRank variants and rank agreement as stored on the Run node, with the lowest agreement per level."""
    variants = _json_value(run.get("pagerank_variants"), {})
    agreement = _json_value(run.get("pagerank_agreement"), [])
    lowest: dict[str, Any] = {}
    for level in ("sources", "documents"):
        items = [a for a in agreement if isinstance(a, dict) and a.get("level") == level]
        valued = [a for a in items if a.get("spearman") is not None]
        if valued:
            pick = min(valued, key=lambda a: (a["spearman"], str(a.get("variant"))))
            lowest[level] = {"variant": pick.get("variant"), "spearman": pick["spearman"], "n": pick.get("n")}
        else:
            lowest[level] = {"variant": None, "spearman": None,
                             "n": max((int(a.get("n") or 0) for a in items), default=None)}
    return {"query": "run_info", "params": {}, "variants": variants, "agreement": agreement, "lowest": lowest}


def document_rows(rows: Sequence[Mapping[str, Any]], words: int, readers: bool) -> list[Row]:
    """Document rows with each summary cut to ``words`` words and the reader path of a readable document
    (``articles/<id>.html``, or ``None``); without reader paths when ``readers`` is false (Requirement 27.4)."""
    out = []
    for row in rows:
        item = dict(row)
        item["summary"] = trim_words(item.get("summary") or "", words) if item.get("summary") else item.get("summary")
        readable = readers and item.get("text_status") in READABLE
        item["reader"] = f"{ARTICLES_DIR}/{item['id']}.html" if readable else None
        out.append(item)
    return out


def _small(row: Mapping[str, Any], fields: Sequence[str], min_n: int) -> list[str]:
    return [f for f in fields if isinstance(row.get(f), int) and row[f] < min_n]


def _clause(sections: Mapping[str, Any], nouns: Mapping[str, Sequence[str]], text: Mapping[str, Any]) -> str:
    partial, full, found = fnd.partial_data(sections)
    if not partial:
        return ""
    return text["partial_clause"].format(read_full=fnd.share_text(full, found, "documents", nouns, text))


def _with_marks(sentence: str, small: Sequence[str], min_n: int, clause: str, text: Mapping[str, Any]) -> str:
    if small:
        sentence += "; " + text["small_base"].format(min_n=min_n)
    return fnd.as_sentence(sentence + clause)


def add_notes(sections: dict[str, Any], ran: Sequence[str], settings: ReportSettings,
              nouns: Mapping[str, Sequence[str]], text: Mapping[str, Any]) -> None:
    """Sentences for the later-statement and region rows, quoting labels and marking bases below
    ``report.min_n`` (Requirements 41.4, 42.3, 42.5)."""
    min_n = int(settings.min_n)
    clause = _clause(sections, nouns, text)
    words = text["sections"]
    later = sections.get("later_statements")
    if later is not None:
        notes = []
        for row in later["rows"]:
            row["small_bases"] = _small(row, ("base",), min_n)
            sentence = words["later_statement_row"].format(
                mentioning=fnd.share_text(row["mentioning"], row["base"], "documents", nouns, text),
                claim=row.get("claim_label") or row.get("claim"), date=row.get("date"),
                statement=row.get("statement_label") or row.get("statement"))
            notes.append(_with_marks(sentence, row["small_bases"], min_n, clause, text))
        later["notes"] = notes
    regions = sections.get("regions")
    if regions is not None:
        notes = []
        for row in regions["rows"]:
            bases = ["documents"] + (["rated"] if "tone" in ran else []) \
                + (["carrying_edges"] if "language" in ran else [])
            row["small_bases"] = _small(row, bases, min_n)
            count = text["figures"]["count"]
            sentence = words["region_row"].format(
                region=row["region"],
                documents=count.format(count=row["documents"], noun=fnd.noun_for("documents", row["documents"],
                                                                                   nouns, text)),
                sources=count.format(count=row["sources"], noun=fnd.noun_for("sources", row["sources"], nouns,
                                                                               text)))
            notes.append(_with_marks(sentence, _small(row, ("documents",), min_n), min_n, clause, text))
            if "tone" in ran and "rated" in row:
                tone = fnd.value_text(row.get("median_tone"), row["rated"], "documents", nouns, text, "rated")
                notes.append(_with_marks(words["region_tone"].format(region=row["region"], tone=tone),
                                         _small(row, ("rated",), min_n), min_n, clause, text))
            if "language" in ran and "carrying_edges" in row:
                hedged = fnd.share_text(row["hedged"], row["carrying_edges"], "claim_mentions", nouns, text)
                notes.append(_with_marks(words["region_framing"].format(region=row["region"], hedged=hedged),
                                         _small(row, ("carrying_edges",), min_n), min_n, clause, text))
        regions["notes"] = notes


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------


def skipped_analyses(run: Mapping[str, Any], adapter: SourceAdapter | None) -> dict[str, str]:
    """Skipped analyses with their reasons: those recorded on the Run node, and with ``adapter`` every analysis
    that does not apply to it."""
    out = {str(k): str(v) for k, v in _json_value(run.get("analyses_skipped"), {}).items()}
    if adapter is not None:
        for spec in ANALYSES:
            reason = skip_reason(spec, adapter)
            if reason is not None:
                out.setdefault(spec.name, reason)
    return dict(sorted(out.items()))


def _status(name: str, ran: Sequence[str], skipped: Mapping[str, str], markers: Mapping[str, str],
            measured: bool = True) -> str:
    if name in skipped and name not in ran:
        return markers["did_not_apply"]
    if name not in ran or not measured:
        return markers["not_measured"]
    return markers["measured"]


def _sum(rows: Sequence[Mapping[str, Any]], field: str, **where: Any) -> int:
    return sum(int(r.get(field) or 0) for r in rows if all(r.get(k) == v for k, v in where.items()))


def build_limits(store: GraphStore, run: Mapping[str, Any], ran: Sequence[str], skipped: Mapping[str, str],
                 text: Mapping[str, Any]) -> dict[str, Any]:
    """Every limit entry, each with its status, so none is left out (Requirements 13.6, 13.7, 27.3, 48.10)."""
    m = text["markers"]
    completeness = []
    for row in store.read("completeness", {"limit": NO_LIMIT}):
        item = dict(row)
        for key in ("unreadable_reasons", "found_by_counts"):
            item[key] = _json_value(item.get(key), {})
        item["discovery"] = _json_value(item.get("discovery"), [])
        completeness.append(item)
    totals = (store.read("completeness_totals") or [{}])[0]
    access = store.read("access_breakdown")
    counted = _sum(access, "documents")
    recorded = bool(completeness) and any(r["listed"] or r["attempted"] for r in completeness)

    agreement = stats.tone_agreement(store)
    quality = _json_value(run.get("language_quality"), {})
    linklist = store.read("link_list_recall")
    budget_notes = []
    for row in completeness:
        hits = int(row["unreadable_reasons"].get("budget") or 0) if isinstance(row["unreadable_reasons"], dict) else 0
        if hits:
            budget_notes.append({"source": row["key"], "kind": "budget", "count": hits})
        for method in row["discovery"] if isinstance(row["discovery"], list) else []:
            for note in method.get("notes") or []:
                if "cap" in str(note) or "budget" in str(note):
                    budget_notes.append({"source": row["key"], "kind": "note", "method": method.get("method"),
                                         "note": str(note)})
    archive_on = bool(run.get("archive_fallback"))
    tone_status = _status("tone", ran, skipped, m)
    purpose = purpose_counts(store)
    extra = {} if purpose is None else {"citation_purpose": {
        "status": m["measured"], "query": "purpose_counts", "params": {},
        **{k: purpose[k] for k in ("with_purpose", "unknown", "reliance", "base")}}}
    return extra | {
        "completeness": {"status": m["measured"] if recorded else m["not_measured"], "query": "completeness",
                         "params": {"limit": NO_LIMIT}, "rows": completeness, "totals": totals},
        "partial_text": {"status": m["measured"], "query": "access_breakdown", "params": {},
                         "count": _sum(access, "documents", text_status="partial"), "base": counted},
        "estimated_dates": {"status": m["measured"], "query": "access_breakdown", "params": {},
                            "count": _sum(access, "estimated_dates"), "base": counted},
        "failed_batches": {
            "tone": {"status": tone_status, "count": run.get("tone_failed_batches") if "tone" in ran else None},
            "claims": {"status": _status("claims", ran, skipped, m),
                       "count": run.get("claims_failed_batches") if "claims" in ran else None}},
        "rater_agreement": {"status": tone_status, "query": "tone_agreement", "params": {},
                            **({k: agreement.get(k) for k in ("rated", "rated_by_three", "exact", "within_one")}
                               if agreement else {"rated": None, "rated_by_three": None, "exact": None,
                                                  "within_one": None})},
        "language_rules": {"status": _status("language", ran, skipped, m, measured=bool(quality)),
                           "families": quality},
        "credit_resolution": {"status": _status("resolution", ran, skipped, m,
                                                measured=run.get("credits_resolved") is not None),
                              "resolved": run.get("credits_resolved"), "unresolved": run.get("credits_unresolved")},
        "pagerank": {"status": _status("rank", ran, skipped, m, measured=run.get("pagerank_iterations") is not None),
                     "converged": run.get("pagerank_converged"), "iterations": run.get("pagerank_iterations"),
                     "final_delta": run.get("pagerank_final_delta"), **{k: v for k, v in sensitivity(run).items()
                                                                       if k in ("variants", "agreement", "lowest")}},
        "link_list": {"status": m["did_not_apply"] if not run.get("linklist_name") else m["measured"],
                      "name": run.get("linklist_name"), "in_scope": run.get("linklist_in_scope"),
                      "found": run.get("linklist_found"), "out_of_scope": run.get("linklist_out_of_scope"),
                      "invalid": run.get("linklist_invalid"), "query": "link_list_recall", "params": {},
                      "rows": linklist},
        "archived": {"status": m["measured"] if archive_on else m["did_not_apply"], "enabled": archive_on,
                     "query": "access_breakdown", "params": {},
                     "documents": _sum(access, "documents", access="archived"), "base": counted,
                     "read_archived": totals.get("read_archived"), "documents_archived": run.get("documents_archived")},
        "skipped_analyses": {"status": m["measured"] if skipped else m["none_recorded"], "analyses": dict(skipped)},
        "model_usage": {"status": m["measured"] if run.get("model_requests_total") else m["none_recorded"],
                        **{k: run.get(f"model_{k}") for k in (
                            "provider", "name", "requests", "input_tokens", "output_tokens", "tokens_estimated",
                            "requests_total", "input_tokens_total", "output_tokens_total", "failed_batches",
                            "failed_batches_total")}},
        "budget_notes": {"status": m["measured"] if budget_notes else m["none_recorded"], "notes": budget_notes},
        # News runs search only registry and included outlets, outlets they link to and seed outlets (Req 11.6).
        "outlet_scope": {"status": m["measured"] if run.get("domain") == "news" else m["did_not_apply"],
                         "applies": run.get("domain") == "news"},
    }


# ---------------------------------------------------------------------------
# The report and the graph files
# ---------------------------------------------------------------------------


def build_graph_view(store: GraphStore, seed: str | None) -> dict[str, Any] | None:
    """The precomputed source view of the citation graph, laid out from ``seed`` (Requirements 27.9, 28.5,
    40.1-40.9); built in ``report/layout.py``."""
    return _normal(layout.build_graph_view(store, seed))


def file_sha256(path: Path | None) -> str | None:
    if path is None:
        return None
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _nouns_block(nouns: Nouns | Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    if isinstance(nouns, Mapping):
        return {"document": list(nouns["document"]), "source": list(nouns["source"])}
    return {"document": list(nouns.document), "source": list(nouns.source)}


def run_block(store: GraphStore, run: Mapping[str, Any], ran: Sequence[str], nouns: Any,
              graph_sha256: str | None) -> dict[str, Any]:
    """The report's run block (Requirement 27.1); the topic is kept exactly as the user wrote it."""
    statements = store.read("statement_mentions", {"limit": NO_LIMIT}) if "statements" in ran else []
    seeds = store.read("seed_documents", {"limit": NO_LIMIT})
    return _normal({
        "id": run.get("id"), "name": run.get("name"), "generation": run.get("generation"),
        "created_at": run.get("created_at"), "adapter": run.get("adapter"), "domain": run.get("domain"),
        "nouns": _nouns_block(nouns), "topic": run.get("topic"), "topic_quoted": f'"{run.get("topic") or ""}"',
        "subject": run.get("subject"), "aliases": list(run.get("aliases") or []),
        "window": {"start": run.get("window_start"), "end": run.get("window_end"), "timezone": run.get("timezone")},
        "event_date": run.get("event_date"),
        "versions": {"tracehound": run.get("tracehound_version"), "relate": run.get("relate_version")},
        "config_sha256": run.get("config_sha256"), "graph_sha256": graph_sha256,
        "analyses_ran": list(ran), "archive_fallback": bool(run.get("archive_fallback")),
        "seeds": {"urls": list(run.get("seed_urls") or []), "listed": run.get("seed_listed"),
                  "read": run.get("seed_read"), "unreadable": run.get("seed_unreadable"), "documents": seeds},
        "statements": [{"key": r["statement"], "label": r["label"], "date": r["date"]} for r in statements],
    })


@dataclass(frozen=True)
class Exported:
    """What ``export_run`` built and wrote."""

    report: dict[str, Any]
    graph: dict[str, Any]
    files: tuple[str, ...]
    analyses: tuple[str, ...]


def build_report(store: GraphStore, *, settings: ReportSettings, nouns: Any, rules: Sequence[fnd.FindingRule],
                 text: Mapping[str, Any], graph_sha256: str | None = None, stage_analyses: Iterable[str] | None = None,
                 adapter: SourceAdapter | None = None) -> tuple[dict[str, Any], list[str]]:
    """``report.json`` as a dict, and the analyses counted as ran."""
    run = stats.run_node(store)
    if not run:
        raise UsageError("the graph holds no Run node; run init first", code="usage.run", field="run")
    ran = effective_analyses(store, run, stage_analyses)
    block = run_block(store, run, ran, nouns, graph_sha256)
    order, sections = build_sections(store, run, ran, settings, block)
    if "documents" in sections:
        sections["documents"]["rows"] = document_rows(sections["documents"]["rows"], settings.summary_words, True)
        sections["documents"]["summary_words"] = int(settings.summary_words)
    if "ranking" in sections:
        sections["ranking"]["sensitivity"] = _normal(sensitivity(run))
    if "citation_graph" in sections:
        sections["citation_graph"]["seed"] = (block["seeds"]["documents"] or [{}])[0].get("id")
    nouns_map = {"documents": tuple(block["nouns"]["document"]), "sources": tuple(block["nouns"]["source"])}
    add_notes(sections, ran, settings, nouns_map, text)
    skipped = skipped_analyses(run, adapter)
    limits = _normal(build_limits(store, run, ran, skipped, text))
    chosen = fnd.choose_findings(sections, block, rules, settings, text) if "findings" in ran else []
    seed = sections.get("citation_graph", {}).get("seed")
    report = {"schema_version": SCHEMA_VERSION, "run": block, "findings": _normal(chosen),
              "section_order": order, "sections": sections, "graph_view": build_graph_view(store, seed) if "citation_graph" in sections else None,
              "limits": limits, "related": build_related(store)}
    reliance = build_reliance(store)
    if reliance is not None:
        report["reliance"] = reliance
    return report, ran


def purpose_counts(store: GraphStore) -> Row | None:
    """The ``purpose_counts`` row when any reference citation was looked up for a purpose (``purpose_from``
    set), else ``None`` (Requirement 10.5)."""
    row = (store.read("purpose_counts") or [{}])[0]
    return {k: int(row.get(k) or 0) for k in ("with_purpose", "unknown", "reliance", "base")} \
        if int(row.get("labelled") or 0) > 0 else None


RELIANCE_QUERIES = {"reach": "reach", "reliance_reach": "reliance_reach", "upstream": "upstream",
                    "reliance_upstream": "reliance_upstream"}


def build_reliance(store: GraphStore) -> dict[str, Any] | None:
    """Per counted document, reach and upstream along all citations and along reliance citations only, for
    runs whose reference citations were looked up for a purpose; ``None`` otherwise (Requirements 10.4, 10.5).
    Documents with no citation either way are left out."""
    if purpose_counts(store) is None:
        return None
    every = {r["id"]: r for r in store.read("reach", {"limit": NO_LIMIT})}
    relied = {r["id"]: r for r in store.read("reliance_reach", {"limit": NO_LIMIT})}
    documents: dict[str, Any] = {}
    for doc in sorted(every):
        a, b = every[doc], relied.get(doc) or {}
        up = len(store.read("upstream", {"id": doc, "limit": NO_LIMIT}))
        up_r = len(store.read("reliance_upstream", {"id": doc, "limit": NO_LIMIT}))
        entry = {"direct": int(a.get("direct") or 0), "total": int(a.get("total") or 0),
                 "others": int(a.get("others") or 0), "upstream": up,
                 "reliance_direct": int(b.get("direct") or 0), "reliance_total": int(b.get("total") or 0),
                 "reliance_upstream": up_r}
        if entry["total"] or entry["upstream"]:
            documents[doc] = entry
    return _normal({"queries": dict(RELIANCE_QUERIES), "params": {"limit": NO_LIMIT}, "documents": documents})


RELATED_QUERIES = ("shared_references", "co_cited")
RELATED_LIMIT = 5


def build_related(store: GraphStore, limit: int = RELATED_LIMIT) -> dict[str, Any]:
    """Related documents for every counted document (Requirements 8.1, 8.2, 8.3): the counted documents that cite
    the same documents or sources, and the documents cited together with it, at most ``limit`` of each.
    Documents with neither are left out."""
    documents: dict[str, Any] = {}
    for row in store.read("counted_documents"):
        entry = {name: store.read(name, {"id": row["id"], "limit": limit}) for name in RELATED_QUERIES}
        if any(entry.values()):
            documents[row["id"]] = entry
    return _normal({"queries": list(RELATED_QUERIES), "params": {"limit": limit}, "documents": documents})


def build_graph(store: GraphStore, run_id: str | None) -> dict[str, Any]:
    """``graph.json``: every node and relationship except Text and Sentence data (Requirements 27.8, 49.15)."""
    nodes = [{"label": n["label"], "key": n["key"], "properties": {k: v for k, v in n["properties"]}}
             for n in store.read("graph_nodes")]
    rels = [dict(r) for r in store.read("graph_relationships")]
    return _normal({"schema_version": SCHEMA_VERSION, "run": run_id, "nodes": nodes, "relationships": rels})


def excerpt_report(report: Mapping[str, Any], raw_documents: Sequence[Mapping[str, Any]] | None,
                   words: int) -> dict[str, Any]:
    """A copy of the report with every summary and quote cut to ``words`` words and no reader paths."""
    out = copy.deepcopy(dict(report))
    documents = out.get("sections", {}).get("documents")
    if documents is not None and raw_documents is not None:
        documents["rows"] = document_rows(raw_documents, words, False)
        documents["summary_words"] = words
    return _trim_all(out, words)


def excerpt_graph(graph: Mapping[str, Any], words: int) -> dict[str, Any]:
    """A copy of ``graph.json`` with every summary and quote cut to ``words`` words."""
    return _trim_all(copy.deepcopy(dict(graph)), words)


def _trim_all(value: Any, words: int) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key == "summary" and isinstance(item, str):
                out[key] = trim_words(item, words)
            elif key == "quotes" and isinstance(item, list):
                out[key] = [trim_words(q, words) if isinstance(q, str) else q for q in item]
            elif key == "reader":
                out[key] = None
            else:
                out[key] = _trim_all(item, words)
        return out
    if isinstance(value, list):
        return [_trim_all(v, words) for v in value]
    return value


def dumps(data: Any) -> bytes:
    """The bytes written for a report file: sorted keys, two-space indent, UTF-8, one trailing newline."""
    return (json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def write_json(path: Path, data: Any) -> None:
    Path(path).write_bytes(dumps(data))


def check_excerpts(value: Any) -> int | None:
    """``--excerpts`` as a word count of at least 1, or ``None``; anything else raises ``UsageError``."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise UsageError(f"--excerpts must be a whole number of words of at least 1, not {value!r}",
                         code="usage.arguments", field="excerpts")
    return value


def export_run(store: GraphStore, out_dir: Path, *, settings: ReportSettings, nouns: Any,
               rules: Sequence[fnd.FindingRule] | None = None, text: Mapping[str, Any] | None = None,
               graph_file: Path | None = None, excerpts: int | None = None,
               stage_analyses: Iterable[str] | None = None, adapter: SourceAdapter | None = None) -> Exported:
    """Write ``report.json`` and ``graph.json`` (and the excerpt copies) to ``out_dir`` (Requirements
    27.1-27.11). Everything is built before the first file is written."""
    excerpts = check_excerpts(excerpts)
    text = text if text is not None else fnd.load_text()
    rules = rules if rules is not None else fnd.load_rules(None, text)
    report, ran = build_report(store, settings=settings, nouns=nouns, rules=rules, text=text,
                               graph_sha256=file_sha256(graph_file), stage_analyses=stage_analyses, adapter=adapter)
    graph = build_graph(store, report["run"]["id"])
    files = {REPORT_FILE: dumps(report), GRAPH_FILE: dumps(graph)}
    if excerpts is not None:
        raw_docs = None
        if "documents" in report["sections"]:
            raw_docs = _normal(read_part(store, "documents_list", {"limit": NO_LIMIT}))
        files[REPORT_EXCERPTS_FILE] = dumps(excerpt_report(report, raw_docs, excerpts))
        files[GRAPH_EXCERPTS_FILE] = dumps(excerpt_graph(graph, excerpts))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        tmp = out_dir / (name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(out_dir / name)
    return Exported(report=report, graph=graph, files=tuple(files), analyses=tuple(ran))


def read_report(path: Path) -> dict[str, Any]:
    """Read ``report.json`` back; raises ``UsageError`` when it is not a schema version 3 report."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UsageError(f"report {str(path)!r} cannot be read: {exc}", code="usage.report") from None
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise UsageError(f"report {str(path)!r} is not a schema version {SCHEMA_VERSION} report",
                         code="usage.report")
    return data


# ---------------------------------------------------------------------------
# The export subcommand
# ---------------------------------------------------------------------------


def _excerpt_words(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number of words of at least 1") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be a whole number of words of at least 1")
    return value


def rules_path(run_dir: Path, settings: ReportSettings) -> Path | None:
    """The run's own findings rules file (``report.findings_rules``, read from the run folder when relative)."""
    path = settings.findings_rules
    if path is None:
        return None
    return path if path.is_absolute() else Path(run_dir) / path


def _export_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound export <run> [--out DIR] [--excerpts N]`` (Requirements 27.1-27.11).

    The findings rules are checked before anything is written. The stage runs
    through ``run_stage`` with ``writes_graph=False``: the graph is opened
    read-only and the export analyses are recorded in ``manifest.json`` only,
    so the ``.rl`` file is unchanged, the recorded SHA-256 is that of the file
    as it stays after export, and two exports of an unchanged graph write
    byte-identical files.
    """
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.config import load_run_config  # noqa: PLC0415
    from tracehound.runs import (  # noqa: PLC0415
        CONFIG_NAME, StageOutcome, check_run_name, graph_path, read_manifest, run_stage,
    )

    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    config = load_run_config(run_dir / CONFIG_NAME)
    adapter = get_adapter(config.adapter)
    excerpts = check_excerpts(args.excerpts)
    text = fnd.load_text()
    rules = fnd.load_rules(rules_path(run_dir, config.report), text)
    out_dir = Path(args.out) if args.out else run_dir / DEFAULT_OUT
    graph_file = graph_path(run_dir)

    def body(sctx: Any) -> Any:
        exported = export_run(sctx.store, out_dir, settings=config.report,
                              nouns=(adapter.nouns_for(config.adapter_settings) if hasattr(adapter, "nouns_for")
                                     else adapter.nouns), rules=rules,
                              text=text, graph_file=graph_file, excerpts=excerpts,
                              stage_analyses=[a.name for a in sctx.analyses], adapter=adapter)
        report = exported.report
        return StageOutcome(ran=[a for a in exported.analyses if a in EXPORT_ANALYSES],
                            result={"out": out_dir.as_posix(), "files": list(exported.files),
                                    "sections": list(report["section_order"]), "findings": len(report["findings"]),
                                    "graph_sha256": report["run"]["graph_sha256"]})

    outcome = run_stage("export", run_dir, adapter, body, writes_graph=False)
    if outcome.exit_code != ExitCode.OK or outcome.result.get("skipped"):
        return outcome
    outcome.text = (f"export: wrote {', '.join(outcome.result['files'])} to {out_dir.as_posix()}; "
                    f"{len(outcome.result['sections'])} sections, {outcome.result['findings']} findings")
    return outcome


def _configure_export(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--out", default=None, metavar="DIR",
                        help=f"folder for report.json and graph.json (default <run folder>/{DEFAULT_OUT})")
    parser.add_argument("--excerpts", type=_excerpt_words, default=None, metavar="N",
                        help="also write report.excerpts.json and graph.excerpts.json with every summary and "
                             "quote cut to N words, for sharing")


register(Command(name="export", help="export the run's graph to report.json and graph.json",
                 configure=_configure_export, handler=_export_handler))


__all__ = [
    "EXPORT_ANALYSES", "RELATED_QUERIES", "RELIANCE_QUERIES", "REPORT_SECTIONS", "SCHEMA_VERSION", "Exported",
    "PartSpec", "SectionSpec",
    "build_graph", "build_graph_view", "build_limits", "build_related", "build_reliance", "build_report",
    "build_sections", "check_excerpts", "document_rows",
    "dumps", "effective_analyses", "excerpt_graph", "excerpt_report", "export_run", "file_sha256", "purpose_counts",
    "read_part",
    "read_report", "run_block", "section_parts", "sensitivity", "write_json",
]
