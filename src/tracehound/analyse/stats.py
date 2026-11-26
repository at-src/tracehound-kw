"""Coverage statistics: thin wrappers over the saved coverage queries (Requirements 18.x, 22.8, 25.3, 25.4,
26.1-26.8, 41.6, 42.1-42.5).

Each function reads one query and returns its rows as plain dicts. Every
figure is computed in the graph; the wrappers only check that each row carries
its base (the count a figure is out of) and decide whether a breakdown applies:

- the tone and language wrappers return ``[]`` when that analysis is not in
  the Run node's ``analyses_ran``; the region, source-table and event rows
  leave out their tone fields when tone did not run and their framing fields
  when language did not;
- the later-statement wrappers return ``[]`` when ``statements`` did not run;
- the event wrapper returns ``[]`` when the run has no event date;
- the region wrappers return ``[]`` when the counted documents fall in fewer
  than two regions, with ``unknown`` counting as one region.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from tracehound.errors import StoreError
from tracehound.graph.interface import GraphStore

# Relate refuses LIMIT null, so "no limit" is passed as a large integer.
NO_LIMIT = 1_000_000_000

Row = dict[str, Any]

TONE_FIELDS = ("rated", "median_tone")
FRAMING_FIELDS = ("carrying_edges", "asserted", "hedged", "denied", "label")
LANGUAGE_COUNT_FIELDS = ("documents_with_loaded", "documents_with_unnamed")


def _checked(rows: list[Row], query: str, bases: Sequence[str]) -> list[Row]:
    """``rows``, after checking that every row holds each base column as a non-negative integer."""
    for row in rows:
        for base in bases:
            value = row.get(base)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise StoreError(f"query {query} returned a row without its base {base!r}: {row!r}",
                                 code="store.base")
    return rows


def _read(store: GraphStore, query: str, bases: Sequence[str], limit: int,
          extra: Mapping[str, Any] | None = None) -> list[Row]:
    return _checked(store.read(query, {**(extra or {}), "limit": limit}), query, bases)


def run_node(store: GraphStore) -> Row:
    """The latest Run node's properties, or an empty dict when the graph holds none."""
    rows = store.read("run_info")
    return rows[0] if rows else {}


def analysis_ran(store: GraphStore, name: str) -> bool:
    """Whether analysis ``name`` is in the Run node's ``analyses_ran``."""
    return name in (run_node(store).get("analyses_ran") or [])


def _without_absent(store: GraphStore, rows: list[Row], language_extra: Sequence[str] = ()) -> list[Row]:
    """``rows`` without the tone fields when tone did not run and the framing fields (and ``language_extra``)
    when language did not."""
    ran = run_node(store).get("analyses_ran") or []
    drop = set()
    if "tone" not in ran:
        drop.update(TONE_FIELDS)
    if "language" not in ran:
        drop.update(FRAMING_FIELDS)
        drop.update(language_extra)
    if not drop:
        return rows
    return [{k: v for k, v in row.items() if k not in drop} for row in rows]


# --- Claims and framing (Requirements 26.1-26.3) ---------------------------------


def first_reporter(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per claim: first_date, the first carriers (those dated first_date with its earliest timestamp, ties kept)
    and the other carriers that day; the base is ``carriers``, the dated counted carriers (Requirements 26.1,
    26.2)."""
    return _read(store, "first_reporter", ("carriers",), limit)


def claim_framing(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per claim and source: asserted, hedged, denied and label counts out of ``base`` carrying edges, ``[]`` when
    the language analysis did not run (Requirement 26.3)."""
    if not analysis_ran(store, "language"):
        return []
    return _read(store, "claim_framing", ("documents", "base"), limit)


# --- Tone agreement (Requirement 22.8) --------------------------------------------


def tone_agreement(store: GraphStore) -> Row:
    """Exact and within-one shares over the ``rated_by_three`` documents scored by all three raters, with the
    ``rated`` count; ``{}`` when tone did not run (Requirement 22.8)."""
    if not analysis_ran(store, "tone"):
        return {}
    rows = _checked(store.read("tone_agreement"), "tone_agreement", ("rated", "rated_by_three"))
    return rows[0] if rows else {"rated": 0, "rated_by_three": 0, "exact": None, "within_one": None}


# --- Per-source coverage (Requirements 25.3, 25.4, 26.4) ---------------------------


def tone_by_source(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per source: median tone and tone bands out of ``rated`` documents, ``[]`` when tone did not run
    (Requirement 26.4)."""
    if not analysis_ran(store, "tone"):
        return []
    return _read(store, "tone_by_source", ("documents", "rated"), limit)


def loaded_words(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per source: documents with loaded words and the loaded-word total, ``[]`` when the language analysis did
    not run (Requirement 25.3)."""
    if not analysis_ran(store, "language"):
        return []
    return _read(store, "loaded_words", ("documents",), limit)


def unnamed_sources(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per source: documents with unnamed sources and their total, ``[]`` when the language analysis did not run
    (Requirement 25.4)."""
    if not analysis_ran(store, "language"):
        return []
    return _read(store, "unnamed_sources", ("documents",), limit)


def timeline_daily(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per date and source: dated counted documents and how many have an estimated date (Requirement 26.6)."""
    return _read(store, "timeline_daily", ("documents",), limit)


def source_table(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """One row per source that published counted documents, with its coverage figures and their bases; tone
    fields only when tone ran, framing and language counts only when language ran (Requirements 26.4-26.6)."""
    rows = _read(store, "source_table", ("documents", "rated", "carrying_edges"), limit)
    return _without_absent(store, rows, LANGUAGE_COUNT_FIELDS)


# --- Before and after the event (Requirements 26.5-26.8) -------------------------


def event_split(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per source and side of the run's event date (before, after, undated), ``[]`` when the run has no event
    date; tone and framing fields only when those analyses ran (Requirements 26.5-26.8)."""
    event = run_node(store).get("event_date")
    if not event:
        return []
    rows = _read(store, "event_split", ("documents", "rated", "carrying_edges"), limit, {"event": event})
    return _without_absent(store, rows)


# --- Later statements (Requirement 41.6) -----------------------------------------


def later_statements(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per claim and statement: carriers dated on or after the statement (``base``) and how many mention it,
    ``[]`` when no statement is configured (Requirement 41.6)."""
    if not analysis_ran(store, "statements"):
        return []
    return _read(store, "later_statements", ("base", "mentioning", "by_link", "by_phrase"), limit)


def later_statements_by_source(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """The later-statement counts per claim, statement and source, ``[]`` when no statement is configured
    (Requirement 41.6)."""
    if not analysis_ran(store, "statements"):
        return []
    return _read(store, "later_statements_by_source", ("base", "mentioning", "by_link", "by_phrase"), limit)


# --- Regions (Requirements 42.1-42.5) --------------------------------------------


def _region_count(store: GraphStore) -> int:
    return len(_read(store, "region_compare", ("sources", "documents", "rated", "carrying_edges"), NO_LIMIT))


def region_compare(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per region (``unknown`` for sources without one): sources, documents and the coverage figures with their
    bases, ``[]`` when fewer than two regions publish counted documents; tone and framing fields only when those
    analyses ran (Requirements 42.1-42.5)."""
    if _region_count(store) < 2:
        return []
    rows = _read(store, "region_compare", ("sources", "documents", "rated", "carrying_edges"), limit)
    return _without_absent(store, rows)


def timeline_region(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per date and region: dated counted documents and estimated dates, ``[]`` when fewer than two regions
    publish counted documents (Requirements 42.1-42.5)."""
    if _region_count(store) < 2:
        return []
    return _read(store, "timeline_region", ("documents",), limit)


def region_unknown_sources(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Sources without a region that published counted documents, ``[]`` when fewer than two regions publish
    counted documents (Requirements 42.1-42.5)."""
    if _region_count(store) < 2:
        return []
    return _read(store, "region_unknown_sources", ("documents",), limit)
