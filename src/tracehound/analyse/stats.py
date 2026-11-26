"""Coverage statistics: thin wrappers over the saved coverage queries (Requirements 18.x, 26.1-26.6, 42.1-42.6).

Each function reads one query and returns its rows as plain dicts. Every
figure is computed in the graph; the wrappers only check that each row carries
its base (the count a figure is out of) and decide whether a breakdown applies:

- the tone and language wrappers return ``[]`` when that analysis is not in
  the Run node's ``analyses_ran``;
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


# --- Claims and framing (Requirements 26.1-26.3) ---------------------------------


def first_reporter(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per claim: first_date, the first carriers (ties on the earliest timestamp kept) and the other carriers that
    day; the base is ``carriers``, the dated counted carriers (Requirements 26.1, 26.2)."""
    return _read(store, "first_reporter", ("carriers",), limit)


def claim_framing(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per claim and source: asserted, hedged, denied and label counts out of ``base`` carrying edges, ``[]`` when
    the language analysis did not run (Requirement 26.3)."""
    if not analysis_ran(store, "language"):
        return []
    return _read(store, "claim_framing", ("documents", "base"), limit)


# --- Per-source coverage (Requirements 26.4-26.6) --------------------------------


def tone_by_source(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per source: median tone and tone bands out of ``rated`` documents, ``[]`` when tone did not run
    (Requirement 26.4)."""
    if not analysis_ran(store, "tone"):
        return []
    return _read(store, "tone_by_source", ("documents", "rated"), limit)


def loaded_words(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per source: documents with loaded words and the loaded-word total, ``[]`` when the language analysis did
    not run (Requirement 26.5)."""
    if not analysis_ran(store, "language"):
        return []
    return _read(store, "loaded_words", ("documents",), limit)


def unnamed_sources(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per source: documents with unnamed sources and their total, ``[]`` when the language analysis did not run
    (Requirement 26.5)."""
    if not analysis_ran(store, "language"):
        return []
    return _read(store, "unnamed_sources", ("documents",), limit)


def timeline_daily(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per date and source: dated counted documents and how many have an estimated date (Requirement 26.6)."""
    return _read(store, "timeline_daily", ("documents",), limit)


def source_table(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """One row per source that published counted documents, with its coverage figures and their bases
    (Requirements 26.4-26.6)."""
    return _read(store, "source_table", ("documents", "rated", "carrying_edges"), limit)


# --- Before and after the event (Requirements 42.1-42.3) -------------------------


def event_split(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per source and side of the run's event date (before, after, undated), ``[]`` when the run has no event
    date (Requirements 42.1-42.3)."""
    event = run_node(store).get("event_date")
    if not event:
        return []
    return _read(store, "event_split", ("documents", "rated", "carrying_edges"), limit, {"event": event})


# --- Regions (Requirements 42.4-42.6) --------------------------------------------


def _regions(store: GraphStore, limit: int) -> list[Row]:
    return _read(store, "region_compare", ("sources", "documents", "rated", "carrying_edges"), limit)


def region_compare(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per region (``unknown`` for sources without one): sources, documents and the coverage figures with their
    bases, ``[]`` when fewer than two regions publish counted documents (Requirements 42.4, 42.5)."""
    rows = _regions(store, limit)
    return rows if len(rows) >= 2 else []


def timeline_region(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Per date and region: dated counted documents and estimated dates, ``[]`` when fewer than two regions
    publish counted documents (Requirement 42.4)."""
    if len(_regions(store, NO_LIMIT)) < 2:
        return []
    return _read(store, "timeline_region", ("documents",), limit)


def region_unknown_sources(store: GraphStore, *, limit: int = NO_LIMIT) -> list[Row]:
    """Sources without a region that published counted documents, ``[]`` when fewer than two regions publish
    counted documents (Requirement 42.6)."""
    if len(_regions(store, NO_LIMIT)) < 2:
        return []
    return _read(store, "region_unknown_sources", ("documents",), limit)
