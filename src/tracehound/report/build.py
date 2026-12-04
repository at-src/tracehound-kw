"""Build the static report site from ``report.json`` (Requirements 11.5, 22.7, 22.9, 23.7, 24.6, 25.6, 26.9,
28.1-28.11, 29.1-29.8, 39.2, 39.5, 41.4, 42.3, 42.6, 43.7, 45.5, 49.12-49.14).

``tracehound report <run> [--out DIR]`` runs after ``export``. It copies the
template in ``report/site/`` into the run's ``report/`` folder (or ``DIR``)
and writes:

- ``data.js``: ``window.TRACEHOUND_DATA`` (``report.json`` as exported) and
  ``window.TRACEHOUND_VIEW`` (the section titles, numbers and every sentence
  of the report, filled from the templates in ``text.json`` with figures,
  bases and the adapter's nouns, plus the table layouts and the document
  filter options). Both are JSON with ``<``, ``>``, ``&``, U+2028 and U+2029
  written as ``\\u`` escapes, so no value can end the script or the line.
- ``articles/<doc id>.html``: a reader page for every document read in full
  or in part, from the ``Text`` node in the run's graph. Every value is
  HTML-escaped; the page has no script, no event-handler attribute and no
  remote resource, and links only ``../style.css``, ``../index.html`` and the
  original page (``http``/``https`` only, ``rel="noopener noreferrer"``).
- ``explorer-queries.json``: the explorer's schema, loading statements and
  saved queries (``report/explorer.copy_saved_queries``). The template copy
  brings ``explorer.html``, ``explorer.js``, ``worker.js`` and the bundled
  engine in ``vendor/``; ``graph.json`` sits next to them, so the explorer
  page works when the folder is served with ``tracehound serve``.

The site opens straight from disk with no network access: ``app.js`` builds
the sections from ``data.js`` with ``textContent`` only, ``documents.js`` the
filterable document list. The same ``report.json`` and graph give
byte-identical files.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import shutil
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import UsageError
from tracehound.report import explorer, export
from tracehound.report import findings as fnd

DATA_FILE = "data.js"
ARTICLES_DIR = export.ARTICLES_DIR
READER_MARKER = "present.js"
READABLE = export.READABLE
SITE_SKIP = frozenset({".gitkeep", "__pycache__", "text.json"})
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
PAGE_SIZE = 200

# The sections in page order. The number shown is the section's place among the sections present, so the
# numbers run 1, 2, 3 ... with no gaps.
SECTION_ORDER: tuple[str, ...] = (
    "covers", "citation_graph", "first_reporter", "origin", "reach", "ranking", "coverage", "later_statements",
    "event_split", "regions", "timeline", "sources", "documents", "limits",
)

_JS_ESCAPES = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026", "\u2028": "\\u2028", "\u2029": "\\u2029"}
_JS_UNSAFE = re.compile("[<>&\u2028\u2029]")

Row = dict[str, Any]


# ---------------------------------------------------------------------------
# data.js
# ---------------------------------------------------------------------------


def finite(value: Any) -> Any:
    """``value`` with every NaN or infinite number replaced by ``None``, which the report shows as not measured."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    if isinstance(value, list):
        return [finite(v) for v in value]
    return value


def js_json(data: Any) -> str:
    """``data`` as JSON safe to place in a script: sorted keys, and ``<``, ``>``, ``&``, U+2028 and U+2029 as
    ``\\u`` escapes (Requirement 28.9)."""
    text = json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return _JS_UNSAFE.sub(lambda m: _JS_ESCAPES[m.group(0)], text)


def data_js(report: Mapping[str, Any], view: Mapping[str, Any]) -> str:
    """The text of ``data.js``."""
    return (f"window.TRACEHOUND_DATA = {js_json(report)};\n"
            f"window.TRACEHOUND_VIEW = {js_json(view)};\n")


# ---------------------------------------------------------------------------
# Wording
# ---------------------------------------------------------------------------


class _Keep(dict):
    """Leaves placeholders it does not know in place, for the ones the page fills at run time."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _cap(word: str) -> str:
    return word[:1].upper() + word[1:]


def safe_url(url: Any) -> str | None:
    """``url`` when it is an ``http`` or ``https`` URL with a host and no spaces or control characters."""
    if not isinstance(url, str) or not url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return url if parts.scheme.lower() in ("http", "https") and parts.netloc else None


class Words:
    """Fills the site templates with nouns, figures and bases."""

    def __init__(self, run: Mapping[str, Any], text: Mapping[str, Any], min_n: int | None) -> None:
        self.text = text
        self.site = text["site"]
        nouns = run.get("nouns") or {"document": ["document", "documents"], "source": ["source", "sources"]}
        d, ds = nouns["document"]
        s, ss = nouns["source"]
        self.nouns = {"documents": (d, ds), "sources": (s, ss)}
        self.names = {"document": d, "documents": ds, "Document": _cap(d), "Documents": _cap(ds),
                      "source": s, "sources": ss, "Source": _cap(s), "Sources": _cap(ss),
                      "event_date": str(run.get("event_date") or ""),
                      "topic": str(run.get("topic_quoted") or f'"{run.get("topic") or ""}"')}
        self.min_n = min_n
        self.not_measured = text["markers"]["not_measured"]

    def fill(self, template: str, **values: Any) -> str:
        shown = {k: self.not_measured if v is None else str(v) for k, v in values.items()}
        return template.format_map(_Keep({**self.names, **shown}))

    def number(self, n: Any) -> str:
        return self.not_measured if n is None else f"{int(n):,}"

    def say(self, key: str, **values: Any) -> str:
        return fnd.as_sentence(self.fill(self.site["sentences"][key], **values))

    def heading(self, key: str, **values: Any) -> str:
        return self.fill(self.site["headings"][key], **values)

    def share(self, count: Any, base: Any, noun: str = "documents", qualifier: str | None = None) -> str:
        if count is None or base is None:
            return self.not_measured
        return fnd.share_text(int(count), int(base), noun, self.nouns, self.text, qualifier)

    def count(self, n: Any, noun: str = "documents", qualifier: str | None = None) -> str:
        if n is None:
            return self.not_measured
        word = fnd.noun_for(noun, int(n), self.nouns, self.text, qualifier)
        return self.text["figures"]["count"].format(count=f"{int(n):,}", noun=word)

    def value(self, v: Any, base: Any, noun: str = "documents", qualifier: str | None = None) -> str:
        return fnd.value_text(v, None if base is None else int(base), noun, self.nouns, self.text, qualifier)

    def score(self, v: Any) -> str:
        return self.not_measured if v is None else fnd.score(float(v))

    def join(self, items: Iterable[Any]) -> str:
        return fnd.join_list(list(items), self.text)

    def quoted(self, label: Any) -> str:
        return f'"{label}"'

    def small(self, sentence: str, base: Any) -> str:
        """``sentence`` with the small-base mark when ``base`` is below ``min_n``."""
        if self.min_n is not None and isinstance(base, int) and base < self.min_n:
            sentence = sentence.rstrip(".") + "; " + self.fill(self.site["sentences"]["small_base"],
                                                                min_n=self.min_n)
        return fnd.as_sentence(sentence)


def block(heading: str | None = None, sentences: Sequence[str] = (), **extra: Any) -> dict[str, Any]:
    """One block of a section: an optional heading, sentences, and optionally ``docs`` (document ids or
    objects shown as document cards), ``items`` (a list), ``table`` or a ``kind`` the page renders itself."""
    out: dict[str, Any] = {"heading": heading, "sentences": list(sentences)}
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def column(w: Words, field: str, kind: str = "text", base: str | None = None, label: str | None = None) -> Row:
    """A table column: the row field, its header, how the page shows it, and for a share the base field."""
    out: Row = {"field": field, "kind": kind, "label": w.fill(w.site["columns"].get(label or field, field))}
    if base is not None:
        out["base"] = base
    return out


def table(columns: Sequence[Row], *, part: str | None = None, rows: Sequence[Mapping[str, Any]] | None = None,
          present: Mapping[str, Any] | None = None) -> Row:
    """A table over the rows of ``part`` (``None`` for the section's main rows) or over ``rows``; with
    ``present``, columns whose field the row does not hold are left out."""
    cols = [c for c in columns if present is None or c["field"] in present]
    out: Row = {"columns": cols}
    if rows is not None:
        out["rows"] = [dict(r) for r in rows]
    else:
        out["part"] = part
    return out


# ---------------------------------------------------------------------------
# Lookups
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Index:
    documents: dict[str, Row]
    source_names: dict[str, str]


def make_index(report: Mapping[str, Any]) -> Index:
    sections = report.get("sections") or {}
    docs = {r["id"]: r for r in (sections.get("documents") or {}).get("rows") or [] if r.get("id")}
    names: dict[str, str] = {}
    for row in (report.get("limits") or {}).get("completeness", {}).get("rows") or []:
        if row.get("key"):
            names[row["key"]] = row.get("name") or row["key"]
    for row in (sections.get("sources") or {}).get("rows") or []:
        if row.get("key"):
            names.setdefault(row["key"], row.get("name") or row["key"])
    for row in docs.values():
        if row.get("source"):
            names.setdefault(row["source"], row.get("source_name") or row["source"])
    return Index(docs, names)


def part_rows(section: Mapping[str, Any], key: str) -> list[Row] | None:
    """The rows of query ``key`` in ``section`` (its main query or one of its parts), or ``None``."""
    if section.get("part") == key:
        return list(section.get("rows") or [])
    part = (section.get("parts") or {}).get(key)
    return None if part is None else list(part.get("rows") or [])


def _part_key(section: Mapping[str, Any], key: str) -> str | None:
    return key if part_rows(section, key) is not None else None


def _region(value: Any) -> str:
    return str(value) if value not in (None, "") else "unknown"


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


def _covers(report: Mapping[str, Any], section: Mapping[str, Any], w: Words, idx: Index) -> list[Row]:
    run = report.get("run") or {}
    out: list[str] = [w.say("topic", topic=w.names["topic"])]
    if run.get("subject"):
        out.append(w.say("subject", subject=run["subject"]))
    if run.get("aliases"):
        out.append(w.say("aliases", aliases=w.join(run["aliases"])))
    window = run.get("window") or {}
    if window.get("start") or window.get("end"):
        out.append(w.say("window", start=window.get("start"), end=window.get("end"),
                         timezone=window.get("timezone") or "UTC"))
    if run.get("event_date"):
        out.append(w.say("event_date"))
    # The sources that published counted documents; an index profile (OpenAlex, CourtListener, a files folder)
    # that published none is not one of them.
    publishers = {r.get("source") for r in idx.documents.values() if r.get("counted") is not False and r.get("source")}
    names = sorted({idx.source_names.get(k, k) for k in publishers} if publishers else idx.source_names.values(),
                   key=str.casefold)
    if names:
        out.append(w.say("sources_list", count=_cap(w.count(len(names), "sources")), names=w.join(names)))
    seeds = run.get("seeds") or {}
    urls = list(seeds.get("urls") or [])
    if urls:
        out.append(w.say("seeds_read", read=w.share(seeds.get("read"), len(urls), "seed_urls")))
        if seeds.get("unreadable"):
            out.append(w.say("seeds_unreadable", unreadable=w.share(seeds["unreadable"], len(urls), "seed_urls")))
    else:
        out.append(w.say("no_seeds"))
    row = (section.get("rows") or [{}])[0]
    if row:
        documents = int(row.get("documents") or 0)
        out.append(w.say("counted", documents=w.count(documents), sources=w.count(row.get("sources"), "sources")))
        if row.get("first_date"):
            out.append(w.say("dated", dated=w.share(row.get("dated"), documents), first=row["first_date"],
                             last=row.get("last_date")))
        elif documents:
            out.append(w.say("dated_none", documents_count=w.count(documents)))
        if row.get("claims") is not None:
            out.append(w.say("claims", claims=f"{int(row['claims']):,}"))
        if row.get("references"):
            out.append(w.say("references", references=f"{int(row['references']):,}"))
        if row.get("cited_sources"):
            out.append(w.say("cited_sources", cited=f"{int(row['cited_sources']):,}"))
    if run.get("generation") is not None:
        out.append(w.say("generation", generation=run["generation"], name=run.get("name") or ""))
    if run.get("created_at"):
        out.append(w.say("created", created_at=run["created_at"]))
    findings = [{"title": f.get("title"), "details": list(f.get("details") or [])}
                for f in report.get("findings") or []]
    return [block(None, out),
            block(w.heading("findings"), [] if findings else [w.say("no_findings")], kind="findings",
                  findings=findings)]


def _citation_graph(section: Mapping[str, Any], w: Words) -> list[Row]:
    rows = section.get("rows") or []
    kinds: dict[str, int] = {}
    for row in rows:
        kinds[str(row.get("kind") or "unknown")] = kinds.get(str(row.get("kind") or "unknown"), 0) + 1
    items = [w.say("graph_kind", kind=k, count=w.count(n, "citations")) for k, n in sorted(kinds.items())]
    return [block(None, [w.say("graph_edges", citations=w.count(len(rows), "citations"))], kind="graph",
                  items=items, missing=w.say("graph_missing"), seed=section.get("seed"))]


def _first_reporter(section: Mapping[str, Any], w: Words, idx: Index) -> list[Row]:
    spread = {r.get("key"): r for r in part_rows(section, "claim_spread") or []}
    out = []
    for row in part_rows(section, "first_reporter") or []:
        firsts = list(row.get("first") or [])
        same = list(row.get("same_day") or [])
        names = list(dict.fromkeys(idx.source_names.get(f.get("source"), f.get("source") or "") for f in firsts))
        sentences = [w.say("first_carried", date=row.get("first_date"), first=w.join(names))]
        if any(f.get("estimated") for f in firsts):
            sentences.append(w.say("first_estimated"))
        sentences.append(w.say("carriers", carriers=w.number(row.get("carriers"))))
        if same:
            sentences.append(w.say("same_day", same_day=w.number(len(same))))
        sp = spread.get(row.get("key"))
        if sp:
            sentences.append(w.say("spread", documents=w.share(sp.get("documents"), sp.get("documents_total")),
                                   sources=w.share(sp.get("sources"), sp.get("sources_total"), "sources")))
        out.append(block(w.heading("claim", claim=row.get("label") or row.get("key")), sentences,
                         docs=firsts + same))
    return out


def _origin(section: Mapping[str, Any], w: Words, idx: Index) -> list[Row]:
    out = []
    for row in section.get("rows") or []:
        label = row.get("label") or row.get("key")
        first = list(row.get("first_documents") or [])
        out.append(block(w.heading("claim", claim=label),
                         [w.say("origin_first", date=row.get("first_date"), first=w.count(len(first)))], docs=first))
        ends = list(row.get("end_points") or [])
        if ends:
            docs = [e for e in ends if e in idx.documents]
            items = [idx.source_names.get(e, str(e)) for e in ends if e not in idx.documents]
            out.append(block(w.heading("end_points", claim=label),
                             [w.say("origin_end", end_points=w.count(len(ends), "end_points"))],
                             docs=docs, items=items))
        else:
            out[-1]["sentences"].append(w.say("origin_no_end"))
    return out


def _reach(section: Mapping[str, Any], w: Words) -> list[Row]:
    out = []
    rows = part_rows(section, "reach")
    if rows is not None:
        reached = [r for r in rows if (r.get("total") or 0) > 0]
        intro = [w.say("reach_intro", reached=_cap(w.share(len(reached), len(rows))))]
        if len(reached) < len(rows):
            intro.append(w.say("reach_others"))
        out.append(block(w.heading("reach_documents"), intro))
        for row in reached:
            out.append(block(None, [w.say("reach_total", total=w.share(row.get("total"), row.get("others"),
                                                                       qualifier="other")),
                                    w.say("reach_direct", direct=_cap(w.share(row.get("direct"), row.get("others"),
                                                                              qualifier="other")))],
                             docs=[{k: row.get(k) for k in ("id", "headline", "source", "date")}]))
    claim = part_rows(section, "claim_reach")
    if claim:
        out.append(block(w.heading("claim_reach"), [], table=table(
            [column(w, "label", "quoted", label="claim"), column(w, "documents", "int"),
             column(w, "sources", "int"), column(w, "first_date", "date")], part="claim_reach")))
    return out


def _pagerank_notes(pagerank: Mapping[str, Any], w: Words) -> list[str]:
    out = []
    if pagerank.get("iterations") is not None:
        if pagerank.get("converged"):
            out.append(w.say("rank_converged", iterations=pagerank["iterations"]))
        else:
            delta = pagerank.get("final_delta")
            out.append(w.say("rank_not_converged", iterations=pagerank["iterations"],
                             delta=w.not_measured if delta is None else f"{float(delta):.3g}"))
    for name, variant in sorted((pagerank.get("variants") or {}).items()):
        if isinstance(variant, Mapping) and variant.get("converged") is False and name != "main":
            out.append(w.say("variant_not_converged", variant=name, iterations=variant.get("iterations")))
    levels = w.site["levels"]
    for level in ("sources", "documents"):
        low = (pagerank.get("lowest") or {}).get(level) or {}
        if not low:
            continue
        name = w.fill(levels[level])
        if low.get("spearman") is not None:
            out.append(w.say("rank_agreement", level=name, spearman=w.score(low["spearman"]),
                             variant=low.get("variant"), n=low.get("n")))
        elif low.get("n") is not None:
            out.append(w.say("rank_agreement_none", level=name, n=low["n"]))
    return out


def _ranking(report: Mapping[str, Any], section: Mapping[str, Any], w: Words) -> list[Row]:
    out = []
    rows = part_rows(section, "source_ranking")
    if rows is not None:
        cols = [column(w, "name", label="source"), column(w, "region", "region"), column(w, "documents", "int"),
                column(w, "total", "score"), column(w, "own_pagerank", "score"),
                column(w, "documents_pagerank", "score"), column(w, "total_d50", "score"),
                column(w, "total_d95", "score"), column(w, "total_unweighted", "score")]
        out.append(block(w.heading("ranking_table"), [w.say("ranking_intro")],
                         table=table(cols, part="source_ranking", present=rows[0] if rows else None)))
    share = part_rows(section, "source_citation_share")
    if share:
        out.append(block(w.heading("citation_share"),
                         [w.say("cited_by", name=r.get("name") or r.get("key"),
                                citing=w.share(r.get("citing"), r.get("counted"))) for r in share]))
    sens = section.get("sensitivity") or {}
    pagerank = {**((report.get("limits") or {}).get("pagerank") or {}), **{k: sens[k] for k in sens
                                                                          if k in ("variants", "lowest")}}
    variants = [{"variant": name, **{k: v for k, v in (data or {}).items()}}
                for name, data in sorted((sens.get("variants") or {}).items()) if isinstance(data, Mapping)]
    notes = _pagerank_notes(pagerank, w)
    if variants or notes:
        out.append(block(w.heading("variants"), notes, table=table(
            [column(w, "variant"), column(w, "damping", "score"), column(w, "weighted", "bool"),
             column(w, "iterations", "int"), column(w, "converged", "bool")], rows=variants) if variants else None))
    agreement = [a for a in sens.get("agreement") or [] if isinstance(a, Mapping)]
    if agreement:
        rows_a = [{**a, "level": w.fill(w.site["levels"].get(str(a.get("level")), str(a.get("level"))))}
                  for a in agreement]
        out.append(block(w.heading("agreement"), [], table=table(
            [column(w, "level"), column(w, "variant"), column(w, "spearman", "score"), column(w, "n", "int")],
            rows=rows_a)))
    return out


def _coverage(section: Mapping[str, Any], w: Words) -> list[Row]:
    out = []
    tone = part_rows(section, "tone_by_source")
    if tone is not None:
        out.append(block(w.heading("tone"),
                         [w.say("tone_scale")] + [w.small(w.say("tone_row", name=r.get("name") or r.get("source"),
                                                                tone=w.value(r.get("median_tone"), r.get("rated"),
                                                                             qualifier="rated")), r.get("rated"))
                                                  for r in tone],
                         table=table([column(w, "name", label="source"), column(w, "documents", "int"),
                                      column(w, "rated", "int"), column(w, "median_tone", "score"),
                                      column(w, "negative", "share", "rated"), column(w, "neutral", "share", "rated"),
                                      column(w, "positive", "share", "rated")], part="tone_by_source")))
    totals = part_rows(section, "claim_framing_totals")
    if totals:
        sentences = []
        for r in totals:
            base = r.get("base")
            sentences.append(w.small(w.say("framing_total", claim=r.get("label") or r.get("key"),
                                           asserted=w.share(r.get("asserted"), base),
                                           hedged=w.share(r.get("hedged"), base),
                                           denied=w.share(r.get("denied"), base),
                                           label=w.share(r.get("label_count"), base)), base))
        out.append(block(w.heading("framing_totals"), sentences))
    if part_rows(section, "claim_framing"):
        out.append(block(w.heading("framing_sources"), [], table=table(
            [column(w, "claim_label", "quoted", label="claim"), column(w, "source_name", label="source"),
             column(w, "asserted", "share", "base"), column(w, "hedged", "share", "base"),
             column(w, "denied", "share", "base"), column(w, "label", "share", "base")], part="claim_framing")))
    loaded = part_rows(section, "loaded_words")
    if loaded:
        out.append(block(w.heading("loaded_words"), [
            w.small(w.say("loaded_row", name=r.get("name") or r.get("source"),
                          with_loaded=w.share(r.get("documents_with_loaded"), r.get("documents")),
                          total=r.get("loaded_total")), r.get("documents")) for r in loaded]))
    unnamed = part_rows(section, "unnamed_sources")
    if unnamed:
        out.append(block(w.heading("unnamed_sources"), [
            w.small(w.say("unnamed_row", name=r.get("name") or r.get("source"),
                          with_unnamed=w.share(r.get("documents_with_unnamed"), r.get("documents")),
                          total=r.get("unnamed_total")), r.get("documents")) for r in unnamed]))
    return out


def _later_statements(section: Mapping[str, Any], w: Words) -> list[Row]:
    out = []
    mentions = part_rows(section, "statement_mentions") or []
    sentences = [w.say("statements_quoted")]
    for r in mentions:
        sentences.append(w.small(w.say("statement_row", mentioning=_cap(w.share(r.get("mentioning"), r.get("base"))),
                                       date=r.get("date"), statement=r.get("label") or r.get("statement"),
                                       by_link=r.get("by_link"), by_phrase=r.get("by_phrase")), r.get("base")))
    out.append(block(w.heading("statements"), sentences))
    if section.get("notes"):
        out.append(block(w.heading("statements_claims"), list(section["notes"])))
    if part_rows(section, "later_statements_by_source"):
        out.append(block(w.heading("statements_sources"), [], table=table(
            [column(w, "source_name", label="source"), column(w, "claim_label", "quoted", label="claim"),
             column(w, "statement_label", "quoted", label="statement"),
             column(w, "mentioning", "share", "base"), column(w, "by_link", "int"), column(w, "by_phrase", "int")],
            part="later_statements_by_source")))
    return out


def _event_split(section: Mapping[str, Any], w: Words) -> list[Row]:
    rows = section.get("rows") or []
    sides = {"before": 0, "after": 0, "undated": 0}
    for r in rows:
        sides[str(r.get("side"))] = sides.get(str(r.get("side")), 0) + int(r.get("documents") or 0)
    total = sum(sides.values())
    sentence = w.say("event_sides", before=_cap(w.share(sides["before"], total)), after=w.share(sides["after"], total),
                     undated=w.share(sides["undated"], total))
    shown = [{**r, "side": w.site["sides"].get(str(r.get("side")), r.get("side"))} for r in rows]
    cols = [column(w, "source_name", label="source"), column(w, "side"), column(w, "documents", "int"), column(w, "rated", "int"),
            column(w, "median_tone", "score"), column(w, "asserted", "share", "carrying_edges"),
            column(w, "hedged", "share", "carrying_edges"), column(w, "citations_made", "int"),
            column(w, "first_carriers", "int")]
    return [block(w.heading("event_table"), [sentence], table=table(cols, rows=shown,
                                                                     present=rows[0] if rows else None))]


def _regions(section: Mapping[str, Any], w: Words) -> list[Row]:
    out = []
    min_n = w.min_n
    for key in ("region_tone_difference", "region_framing_difference"):
        params = ((section.get("parts") or {}).get(key) or {}).get("params") or {}
        if min_n is None and params.get("min_n") is not None:
            min_n = int(params["min_n"])
    rows = part_rows(section, "region_compare") or []
    sentences = list(section.get("notes") or [])
    if min_n is not None:
        sentences += [w.say("region_small", region=r.get("region"), min_n=min_n) for r in rows
                      if isinstance(r.get("documents"), int) and r["documents"] < min_n]
    out.append(block(w.heading("regions_summary"), sentences, table=table(
        [column(w, "region"), column(w, "sources", "int"), column(w, "documents", "int"), column(w, "rated", "int"),
         column(w, "median_tone", "score"), column(w, "hedged", "share", "carrying_edges")],
        part="region_compare", present=rows[0] if rows else None)))
    unknown = part_rows(section, "region_unknown_sources")
    if unknown:
        items = [w.fill(w.site["sentences"]["region_unknown_item"], name=r.get("name") or r.get("key"),
                        documents=w.count(r.get("documents"))) for r in unknown]
        out.append(block(w.heading("regions_unknown"),
                         [w.say("region_unknown", count=w.number(len(unknown)), names=w.join(items))]))
    tone = part_rows(section, "region_tone_difference")
    if tone:
        out.append(block(w.heading("region_tone"), [
            w.say("region_tone_row", tone_a=w.value(r.get("tone_a"), r.get("rated_a"), qualifier="rated"),
                  region_a=r.get("region_a"), tone_b=w.value(r.get("tone_b"), r.get("rated_b"), qualifier="rated"),
                  region_b=r.get("region_b")) for r in tone]))
    framing = part_rows(section, "region_framing_difference")
    if framing:
        out.append(block(w.heading("region_framing"), [
            w.say("region_framing_row", region_a=r.get("region_a"), region_b=r.get("region_b"),
                  hedged_a=w.share(r.get("hedged_a"), r.get("edges_a"), "claim_mentions"),
                  hedged_b=w.share(r.get("hedged_b"), r.get("edges_b"), "claim_mentions")) for r in framing]))
    if part_rows(section, "timeline_region"):
        out.append(block(w.heading("timeline_region"), [], table=table(
            [column(w, "date", "date"), column(w, "region"), column(w, "documents", "int")],
            part="timeline_region")))
    return out


def _timeline(section: Mapping[str, Any], w: Words) -> list[Row]:
    days: dict[str, dict[str, int]] = {}
    for r in section.get("rows") or []:
        day = days.setdefault(str(r.get("date")), {"documents": 0, "estimated": 0})
        day["documents"] += int(r.get("documents") or 0)
        day["estimated"] += int(r.get("estimated") or 0)
    rows = [{"date": d, **v} for d, v in sorted(days.items())]
    total = sum(r["documents"] for r in rows)
    sentences = []
    if rows:
        sentences.append(w.say("timeline_total", count=w.number(total), first=rows[0]["date"],
                               last=rows[-1]["date"]))
        sentences.append(w.say("timeline_estimated", estimated=_cap(w.share(sum(r["estimated"] for r in rows),
                                                                            total))))
    return [block(None, sentences, table=table(
        [column(w, "date", "date"), column(w, "documents", "bar"), column(w, "estimated", "int")], rows=rows))]


def _sources(section: Mapping[str, Any], w: Words) -> list[Row]:
    rows = section.get("rows") or []
    cols = [column(w, "name", label="source"), column(w, "region", "region"), column(w, "kind"),
            column(w, "documents", "int"), column(w, "listed", "int"), column(w, "read_full", "int"),
            column(w, "read_partial", "int"), column(w, "unreadable", "int"), column(w, "citations_made", "int"),
            column(w, "citations_received", "int"), column(w, "rated", "int"), column(w, "median_tone", "score"),
            column(w, "asserted", "share", "carrying_edges"), column(w, "hedged", "share", "carrying_edges"),
            column(w, "documents_with_loaded", "share", "documents", label="with_loaded"),
            column(w, "documents_with_unnamed", "share", "documents", label="with_unnamed"),
            column(w, "pagerank", "score")]
    return [block(None, [w.say("sources_intro")], table=table(cols, part=section.get("part"),
                                                                present=rows[0] if rows else None))]


def document_filters(rows: Sequence[Mapping[str, Any]], run: Mapping[str, Any]) -> Row:
    """The options of the document list's filters (Requirements 29.1-29.8): every value found in the rows, with
    ``unknown`` for a missing region, type or status and ``direct`` for a missing access route."""
    def values(field: str, default: str) -> list[str]:
        return sorted({str(r.get(field)) if r.get(field) not in (None, "") else default for r in rows})

    sources: dict[str, str] = {}
    for r in rows:
        key = str(r.get("source") or "unknown")
        sources.setdefault(key, str(r.get("source_name") or key))
    dates = sorted(str(r["date"]) for r in rows if r.get("date"))
    tones = [float(r["tone"]) for r in rows if r.get("tone") is not None]
    ran = set(run.get("analyses_ran") or [])
    return {"sources": [{"value": k, "label": v} for k, v in sorted(sources.items(), key=lambda kv: (kv[1].casefold(),
                                                                                                    kv[0]))],
            "regions": values("region", "unknown"), "types": values("type", "unknown"),
            "statuses": values("status", "unknown"), "access": values("access", "direct"),
            "date_min": dates[0] if dates else None, "date_max": dates[-1] if dates else None,
            "event_date": run.get("event_date") or None,
            "tone": "tone" in ran or bool(tones), "tone_min": -2, "tone_max": 2,
            "page_size": PAGE_SIZE}


def _documents(report: Mapping[str, Any], section: Mapping[str, Any], w: Words) -> list[Row]:
    rows = section.get("rows") or []
    sentences = [w.say("documents_intro", words=section.get("summary_words") or ""), w.say("documents_links")]
    return [block(None, sentences, kind="documents", filters=document_filters(rows, report.get("run") or {}))]


def _status_line(w: Words, key: str, status: Any) -> str:
    return w.say("status", label=w.fill(w.site["limit_labels"][key]), status=status)


def _limits(report: Mapping[str, Any], w: Words) -> list[Row]:
    limits = report.get("limits") or {}
    m = w.text["markers"]
    out = []

    comp = limits.get("completeness") or {}
    if comp.get("status") == m["measured"]:
        t = comp.get("totals") or {}
        found = t.get("found")
        sentences = [w.say("read_full", read_full=_cap(w.share(t.get("read_full"), found))),
                     w.say("read_partial", read_partial=_cap(w.share(t.get("read_partial"), found))),
                     w.say("unreadable", unreadable=_cap(w.share(t.get("unreadable"), found)))]
        if t.get("read_archived"):
            sentences.append(w.say("read_archived", read_archived=_cap(w.share(t["read_archived"], found))))
        sentences.append(w.say("blocked", blocked=_cap(w.share(t.get("blocked_sources"), t.get("sources"),
                                                               "sources"))))
        items = []
        for row in comp.get("rows") or []:
            name = row.get("name") or row.get("key")
            reasons = row.get("unreadable_reasons") if isinstance(row.get("unreadable_reasons"), Mapping) else {}
            if reasons:
                items.append(w.say("source_reasons", name=name, reasons=w.join(
                    w.fill(w.site["sentences"]["reason_item"], reason=k, count=v) for k, v in sorted(reasons.items()))))
            if row.get("access_note"):
                items.append(w.say("access_note", name=name, note=row["access_note"]))
        cols = [column(w, "name", label="source"), column(w, "listed", "int"), column(w, "attempted", "int"),
                column(w, "found", "int"), column(w, "read_full", "share", "found"),
                column(w, "read_partial", "share", "found"), column(w, "read_archived", "int"),
                column(w, "unreadable", "int"), column(w, "access_status")]
        out.append(block(w.heading("completeness"), sentences, table=table(cols, rows=comp.get("rows") or [])))
        if items:
            out.append(block(w.heading("unreadable_reasons"), [], items=items))
    else:
        out.append(block(w.heading("completeness"), [_status_line(w, "completeness", comp.get("status"))]))

    for key in ("partial_text", "estimated_dates"):
        entry = limits.get(key) or {}
        if entry.get("status") == m["measured"]:
            out.append(block(w.heading(key), [w.say(key, count=_cap(w.share(entry.get("count"), entry.get("base"))))]))
        else:
            out.append(block(w.heading(key), [_status_line(w, key, entry.get("status"))]))

    failed = limits.get("failed_batches") or {}
    lines = []
    for stage in ("tone", "claims"):
        entry = failed.get(stage) or {}
        if entry.get("status") == m["measured"]:
            lines.append(w.say("failed_batch", stage=stage, count=int(entry.get("count") or 0)))
        else:
            lines.append(w.say("failed_batch_status", stage=stage, status=entry.get("status")))
    out.append(block(w.heading("failed_batches"), lines))

    rater = limits.get("rater_agreement") or {}
    if rater.get("status") == m["measured"]:
        three = rater.get("rated_by_three")
        lines = [w.say("rated_by_three", rated_by_three=_cap(w.share(three, rater.get("rated"))))]
        for key in ("exact", "within_one"):
            share = rater.get(key)
            if share is not None and three:
                lines.append(w.say(key, **{key: w.share(round(float(share) * int(three)), three)}))
        if (limits.get("model_usage") or {}).get("provider") == "agent":
            lines.append(w.say("rater_independence"))
        out.append(block(w.heading("rater_agreement"), lines))
    else:
        out.append(block(w.heading("rater_agreement"), [_status_line(w, "rater_agreement", rater.get("status"))]))

    lang = limits.get("language_rules") or {}
    families = lang.get("families") if isinstance(lang.get("families"), Mapping) else {}
    lines = []
    for family, kinds in sorted(families.items()):
        for kind in ("main", "holdout"):
            entry = (kinds or {}).get(kind) if isinstance(kinds, Mapping) else None
            if not isinstance(entry, Mapping):
                continue
            sample = w.site["samples"][kind]
            lines.append(w.say("language_precision", family=family, sample=sample,
                               correct=w.share(entry.get("correct"), entry.get("marked_hits"), "marked_hits")))
            if entry.get("recall") is not None:
                lines.append(w.say("language_recall", family=family, sample=sample,
                                   recall=int(float(entry["recall"]) * 100 + 0.5),
                                   misses=w.count(entry.get("marked_misses"), "marked_misses"),
                                   hits=w.count(entry.get("marked_hits"), "marked_hits")))
            else:
                lines.append(w.say("language_recall_none", family=family, sample=sample))
    out.append(block(w.heading("language_rules"),
                     lines or [_status_line(w, "language_rules", lang.get("status") or m["not_measured"])]))

    credit = limits.get("credit_resolution") or {}
    if credit.get("status") == m["measured"] and credit.get("resolved") is not None:
        base = int(credit.get("resolved") or 0) + int(credit.get("unresolved") or 0)
        out.append(block(w.heading("credit_resolution"),
                         [w.say("credits", resolved=_cap(w.share(credit["resolved"], base, "credits")))]))
    else:
        out.append(block(w.heading("credit_resolution"),
                         [_status_line(w, "credit_resolution", credit.get("status"))]))

    pagerank = limits.get("pagerank") or {}
    notes = _pagerank_notes(pagerank, w) if pagerank.get("status") == m["measured"] else []
    out.append(block(w.heading("pagerank"), notes or [_status_line(w, "pagerank", pagerank.get("status"))]))

    link = limits.get("link_list") or {}
    if link.get("status") == m["measured"]:
        lines = [w.say("link_list", name=link.get("name"),
                       found=w.share(link.get("found"), link.get("in_scope"), "links", qualifier="in-scope")),
                 w.say("link_list_other", out_of_scope=_cap(w.count(link.get("out_of_scope"), "links")),
                       invalid=w.count(link.get("invalid"), "links"))]
        cols = [column(w, "name", label="source"), column(w, "in_scope", "int"),
                column(w, "found", "share", "in_scope"), column(w, "seen_not_kept", "int"),
                column(w, "not_found", "int")]
        out.append(block(w.heading("link_list"), lines, table=table(cols, rows=link.get("rows") or [])
                         if link.get("rows") else None))
    else:
        out.append(block(w.heading("link_list"), [_status_line(w, "link_list", link.get("status"))]))

    archived = limits.get("archived") or {}
    if archived.get("enabled"):
        out.append(block(w.heading("archived"), [w.say("archived", documents=_cap(
            w.share(archived.get("documents"), archived.get("base"))))]))
    else:
        out.append(block(w.heading("archived"), [_status_line(w, "archived", archived.get("status")),
                                                 w.say("archive_off")]))

    skipped = limits.get("skipped_analyses") or {}
    analyses = skipped.get("analyses") or {}
    if analyses:
        out.append(block(w.heading("skipped_analyses"), [], items=[
            w.say("skipped", analysis=k, reason=v) for k, v in sorted(analyses.items())]))
    else:
        out.append(block(w.heading("skipped_analyses"),
                         [_status_line(w, "skipped_analyses", skipped.get("status"))]))

    usage = limits.get("model_usage") or {}
    if usage.get("status") == m["measured"]:
        lines = [w.say("model_usage", requests=_cap(w.count(usage.get("requests_total"), "requests")),
                       provider=usage.get("provider") or w.not_measured,
                       input_tokens=f"{int(usage.get('input_tokens_total') or 0):,}",
                       output_tokens=f"{int(usage.get('output_tokens_total') or 0):,}")]
        if usage.get("tokens_estimated"):
            lines.append(w.say("model_estimated"))
        out.append(block(w.heading("model_usage"), lines))
    else:
        out.append(block(w.heading("model_usage"), [_status_line(w, "model_usage", usage.get("status"))]))

    budget = limits.get("budget_notes") or {}
    notes = budget.get("notes") or []
    if notes:
        items = []
        for n in notes:
            if n.get("kind") == "budget":
                items.append(w.say("budget_hits", source=n.get("source"), count=w.count(n.get("count"))))
            else:
                items.append(w.say("budget_note", source=n.get("source"), note=n.get("note")))
        out.append(block(w.heading("budget_notes"), [], items=items))
    else:
        out.append(block(w.heading("budget_notes"), [_status_line(w, "budget_notes", budget.get("status"))]))

    scope = limits.get("outlet_scope") or {}
    if scope.get("applies"):
        out.append(block(w.heading("outlet_scope"), [w.say("outlet_scope")]))
    return out


def build_view(report: Mapping[str, Any], text: Mapping[str, Any] | None = None, *,
               min_n: int | None = None) -> dict[str, Any]:
    """Every section's number, title and blocks of sentences and tables, in page order, for the sections in
    ``report["sections"]`` only (Requirements 28.1-28.8); ``min_n`` marks small bases."""
    text = text if text is not None else fnd.load_text()
    run = report.get("run") or {}
    w = Words(run, text, min_n)
    idx = make_index(report)
    sections = report.get("sections") or {}
    builders = {
        "covers": lambda s: _covers(report, s, w, idx),
        "citation_graph": lambda s: _citation_graph(s, w),
        "first_reporter": lambda s: _first_reporter(s, w, idx),
        "origin": lambda s: _origin(s, w, idx),
        "reach": lambda s: _reach(s, w),
        "ranking": lambda s: _ranking(report, s, w),
        "coverage": lambda s: _coverage(s, w),
        "later_statements": lambda s: _later_statements(s, w),
        "event_split": lambda s: _event_split(s, w),
        "regions": lambda s: _regions(s, w),
        "timeline": lambda s: _timeline(s, w),
        "sources": lambda s: _sources(s, w),
        "documents": lambda s: _documents(report, s, w),
        "limits": lambda s: _limits(report, w),
    }
    out = []
    for key in SECTION_ORDER:
        if key not in sections:
            continue
        out.append({"key": key, "number": len(out) + 1, "title": w.fill(w.site["titles"][key]),
                    "blocks": builders[key](sections[key])})
    labels = {k: w.fill(v) for k, v in w.site["labels"].items()}
    return {"title": w.fill(w.site["page_title"]),
            "run_line": w.fill(w.site["run_line"], name=run.get("name") or "", generation=run.get("generation")),
            "labels": labels, "nouns": {k: list(v) for k, v in w.nouns.items()}, "sections": out}


def view_sentences(view: Mapping[str, Any]) -> list[str]:
    """Every sentence, heading, title and list item in ``view``, for checks."""
    out = [view.get("title") or "", view.get("run_line") or ""]
    for section in view.get("sections") or []:
        out.append(section["title"])
        for b in section["blocks"]:
            out += [b.get("heading") or ""] + list(b.get("sentences") or []) + list(b.get("items") or [])
            if b.get("missing"):
                out.append(b["missing"])
            for f in b.get("findings") or []:
                out += [f.get("title") or ""] + list(f.get("details") or [])
            for c in (b.get("table") or {}).get("columns") or []:
                out.append(c["label"])
    return [s for s in out if s]


# ---------------------------------------------------------------------------
# Reader pages
# ---------------------------------------------------------------------------


def paragraphs(text: str) -> list[str]:
    """The text split into paragraphs on line breaks; blank lines and surrounding spaces dropped."""
    return [p.strip() for p in re.split(r"\r\n|\r|\n", text or "") if p.strip()]


def reader_page(doc: Mapping[str, Any], body: str | None, view: Mapping[str, Any]) -> str:
    """The HTML of one reader page: headline, source, date, the original link and the text as paragraphs; every
    value escaped, no script and no remote resource (Requirements 28.10, 49.12-49.14)."""
    labels = view["labels"]

    def e(value: Any) -> str:
        return html.escape(str(value), quote=True)

    headline = doc.get("headline") or labels["untitled"]
    meta = [str(doc.get("source_name") or doc.get("source") or "")]
    if doc.get("date"):
        meta.append(str(doc["date"]) + (f" ({labels['estimated']})" if doc.get("date_estimated") else ""))
    if doc.get("access") == "archived":
        meta.append(labels["archived"])
    lines = ["<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             '<meta name="referrer" content="no-referrer">', f"<title>{e(headline)}</title>",
             '<link rel="stylesheet" href="../style.css">', "</head>", '<body class="reader">',
             f'<nav><a href="../index.html">{e(labels["back"])}</a></nav>', "<article>",
             f"<h1>{e(headline)}</h1>", f'<p class="meta">{e(", ".join(m for m in meta if m))}</p>']
    url = safe_url(doc.get("url"))
    if url:
        lines.append(f'<p><a href="{e(url)}" rel="noopener noreferrer">{e(labels["original"])}</a></p>')
    if body is None:
        lines.append(f'<p class="note">{e(labels["no_text"])}</p>')
    else:
        lines.append(f'<p class="note">{e(labels["saved_copy"])}</p>')
        if doc.get("text_status") == "partial":
            lines.append(f'<p class="note">{e(labels["partial_copy"])}</p>')
        lines += [f"<p>{e(p)}</p>" for p in paragraphs(body)]
    lines += ["</article>", "</body>", "</html>", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The site
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BuiltSite:
    out_dir: Path
    files: tuple[str, ...]
    readers: tuple[str, ...]


def site_template() -> Path:
    return Path(str(resources.files("tracehound.report").joinpath("site")))


def _copy_template(src: Path, dst: Path) -> list[str]:
    copied = []
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if any(part in SITE_SKIP for part in rel.parts) or path.is_dir():
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        copied.append(rel.as_posix())
    return copied


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    tmp.replace(path)


SITE_DATA_FILE = "site-data.js"


def view_limits(view: Mapping[str, Any]) -> list[str]:
    """The sentences of the report's limits section, for the site's limits list."""
    for section in view.get("sections") or []:
        if section.get("key") == "limits":
            return [s for b in section.get("blocks") or [] for s in b.get("sentences") or []]
    return []


def build_site(report: Mapping[str, Any], texts: Mapping[str, str], out_dir: Path, *,
               text: Mapping[str, Any] | None = None, min_n: int | None = None,
               template: Path | None = None, graph: Mapping[str, Any] | None = None) -> BuiltSite:
    """Copy the site template to ``out_dir`` and write ``data.js`` and the reader pages.

    ``texts`` maps document ids to their full text. A reader page is written
    for every document row with a reader path whose text status is ``full`` or
    ``partial``; a document without saved text gets a page that says so. Reader
    pages left from an earlier build that no longer apply are removed.
    """
    text = text if text is not None else fnd.load_text()
    report = finite(json.loads(json.dumps(report)))
    view = build_view(report, text, min_n=min_n)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = _copy_template(template or site_template(), out_dir)

    articles = out_dir / ARTICLES_DIR
    readers: list[str] = []
    documents = (report.get("sections") or {}).get("documents") or {}
    pages: dict[str, str] = {}
    for row in documents.get("rows") or []:
        doc_id = str(row.get("id") or "")
        if not row.get("reader"):
            continue
        if row.get("text_status") not in READABLE or not SAFE_ID.fullmatch(doc_id):
            row["reader"] = None
            continue
        row["reader"] = f"{ARTICLES_DIR}/{doc_id}.html"
        pages[f"{doc_id}.html"] = reader_page(row, texts.get(doc_id), view)
    if pages:
        articles.mkdir(exist_ok=True)
    if articles.is_dir():
        for old in sorted(articles.glob("*.html")):
            if old.name not in pages:
                old.unlink()
    for name, page in sorted(pages.items()):
        _write(articles / name, page)
        readers.append(f"{ARTICLES_DIR}/{name}")
    # The pages link reader pages only when this marker loads, so a copy of the site without
    # articles/ (as in the shipped examples) shows no dead links.
    marker = articles / READER_MARKER
    if pages:
        _write(marker, "window.TRACEHOUND_READER = true;\n")
    elif marker.exists():
        marker.unlink()

    _write(out_dir / DATA_FILE, data_js(report, view))
    files.append(DATA_FILE)
    from tracehound.report.site_data import site_payload  # noqa: PLC0415

    payload = site_payload(report, graph or {"nodes": [], "relationships": []})
    payload["data"]["meta"]["limits"] = view_limits(view)
    _write(out_dir / SITE_DATA_FILE, f"window.TRACEHOUND_SITE = {js_json(finite(payload))};\n")
    files.append(SITE_DATA_FILE)
    files.append(explorer.copy_saved_queries(out_dir).name)
    return BuiltSite(out_dir=out_dir, files=tuple(sorted(files)), readers=tuple(readers))


def reader_texts(store: Any) -> dict[str, str]:
    """Document id -> full text for documents read in full or in part, through ``texts_for_reader``."""
    return {str(r["id"]): str(r["text"] or "") for r in store.read("texts_for_reader")}


# ---------------------------------------------------------------------------
# The report subcommand
# ---------------------------------------------------------------------------


def _report_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound report <run> [--out DIR]`` (Requirements 28.1, 28.9-28.11).

    Runs after ``export`` through ``run_stage`` with ``writes_graph=False``, so
    the graph is opened read-only and left unchanged. Reads ``report.json`` and
    ``graph.json`` from the run's ``report/`` folder, the documents' text
    from the graph, and writes the site to ``report/`` or ``DIR``. A
    ``report.json`` whose ``graph_sha256`` differs from the SHA-256 of the
    ``.rl`` file is refused with USAGE: run ``export`` first.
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
    source_dir = run_dir / export.DEFAULT_OUT
    out_dir = Path(args.out) if args.out else source_dir

    def body(sctx: Any) -> Any:
        report_file = source_dir / export.REPORT_FILE
        if not report_file.is_file():
            raise UsageError(f"run {run_dir.name!r} has no {export.DEFAULT_OUT}/{export.REPORT_FILE}; run export "
                             "first", code="usage.stage_order", field="export")
        report = export.read_report(report_file)
        current = export.file_sha256(graph_path(run_dir))
        if (report.get("run") or {}).get("graph_sha256") != current:
            raise UsageError(f"{export.DEFAULT_OUT}/{export.REPORT_FILE} of run {run_dir.name!r} was exported from "
                             "another state of the graph; run export first", code="usage.stage_order",
                             field="export")
        graph_file = source_dir / export.GRAPH_FILE
        graph = json.loads(graph_file.read_text(encoding="utf-8")) if graph_file.is_file() else None
        built = build_site(report, reader_texts(sctx.store), out_dir, min_n=int(config.report.min_n), graph=graph)
        copied = []
        if out_dir.resolve() != source_dir.resolve():
            for name in (export.REPORT_FILE, export.GRAPH_FILE):
                if (source_dir / name).is_file():
                    shutil.copyfile(source_dir / name, out_dir / name)
                    copied.append(name)
        index = (out_dir / "index.html").as_posix()
        return StageOutcome(result={"out": out_dir.as_posix(), "index": index, "files": list(built.files) + copied,
                                    "readers": len(built.readers)})

    outcome = run_stage("report", run_dir, adapter, body, writes_graph=False)
    if not outcome.result.get("skipped") and "index" in outcome.result:
        outcome.text = (f"report: wrote the site to {outcome.result['out']} with {outcome.result['readers']} "
                        f"reader pages; open {outcome.result['index']}")
    return outcome


def _configure_report(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--out", default=None, metavar="DIR",
                        help=f"folder for the site (default <run folder>/{export.DEFAULT_OUT})")


register(Command(name="report", help="build the static report site from report.json",
                 configure=_configure_report, handler=_report_handler))


__all__ = ["DATA_FILE", "SECTION_ORDER", "BuiltSite", "build_site", "build_view", "data_js", "document_filters",
           "js_json", "paragraphs", "reader_page", "reader_texts", "safe_url", "view_sentences"]
