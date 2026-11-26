"""Coverage queries and their wrappers (Requirements 18.x, 26.1-26.6, 42.1-42.6)."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.analyse import stats
from tracehound.collect.rows import document_row
from tracehound.graph.interface import open_store

# Test-only writes for values other stages set (CARRIES.how, language counts, PageRank).
SET_HOW = ("UNWIND $rows AS r MATCH (:Document {id: r.doc})-[k:CARRIES]->(:Claim {key: r.claim}) "
           "SET k.how = r.how")
SET_DOC = ("UNWIND $rows AS r MATCH (d:Document {id: r.id}) "
           "SET d.loaded_words_total = r.loaded, d.unnamed_sources = r.unnamed, d.pagerank = r.pagerank")


def raw(store, text, rows):
    store._committed(text, {"rows": rows}, "test write")


def _source(key, region):
    return {"key": key, "in_corpus": True, "name": key.upper(), "region": region, "kind": "outlet",
            "access_status": None, "access_note": None}


def build(store, sources, docs, carries=(), analyses=("tone", "language"), event=None, cites=()):
    """Sources ``{key: region}``; docs ``{id: (source, date, published_at, estimated)}``; carries
    ``(doc, claim, how)``; cites ``(from, to_doc)``."""
    store.write("upsert_sources", [_source(k, r) for k, r in sorted(sources.items())])
    store.write("upsert_documents", [
        document_row(id=i, status="ok", counted=True, type="article", date=date, published_at=ts,
                     date_estimated=est, headline=f"H {i}", url=f"https://x.test/{i}", copies=0)
        for i, (_, date, ts, est) in sorted(docs.items())])
    store.write("upsert_published", [{"source_key": s, "document_id": i} for i, (s, *_ ) in sorted(docs.items())])
    claims = sorted({c for _, c, _ in carries})
    if claims:
        store.write("upsert_claims", [{"key": c, "label": f"claim {c}", "groups": [], "generation": 1}
                                      for c in claims])
        store.write("upsert_carries", [{"doc_id": d, "claim_key": c, "sentence_indexes": [0], "quotes": []}
                                       for d, c, _ in carries])
        raw(store, SET_HOW, [{"doc": d, "claim": c, "how": h} for d, c, h in carries])
    if cites:
        store.write("upsert_cites_doc", [{"from_id": a, "to_id": b, "kind": "link", "resolution": "url",
                                          "evidence": "e", "count": 1, "sentence_indexes": [], "later": False}
                                         for a, b in cites])
    store.run("upsert_run", {"id": "run-1", "props": {"generation": 1, "analyses_ran": list(analyses),
                                                      "event_date": event}})


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "g.rl")
    s.ensure_schema()
    yield s
    s.close()


SOURCES = {"a": "uk", "b": "us", "c": None}
DOCS = {
    "a1": ("a", "2025-03-01", "2025-03-01T08:00:00Z", False),
    "b1": ("b", "2025-03-01", "2025-03-01T08:00:00Z", False),
    "c1": ("c", "2025-03-01", None, True),
    "a2": ("a", "2025-03-02", None, False),
    "b2": ("b", None, None, False),
}
CARRIES = [("a1", "k1", "asserted"), ("b1", "k1", "hedged"), ("c1", "k1", None),
           ("a2", "k1", "label"), ("b2", "k1", "denied"), ("a2", "k2", "asserted"), ("b2", "k2", "asserted")]


@pytest.fixture
def full(store):
    build(store, SOURCES, DOCS, CARRIES, event="2025-03-02", cites=[("a2", "a1"), ("b1", "a1")])
    store.write("set_tone", [
        {"id": "a1", "tone": -1.0, "tone_raters": 3, "tone_spread": 0, "tone_scores": [-1, -1, -1]},
        {"id": "a2", "tone": 1.0, "tone_raters": 3, "tone_spread": 0, "tone_scores": [1, 1, 1]}])
    raw(store, SET_DOC, [{"id": "a1", "loaded": 2, "unnamed": 0, "pagerank": 0.25},
                         {"id": "b1", "loaded": 0, "unnamed": 1, "pagerank": None}])
    return store


def test_first_reporter_ties_same_day_and_undated(full):
    """Tied earliest timestamps give several first carriers; a date-only carrier counts as end of day; undated
    carriers are left out (Requirements 26.1, 26.2)."""
    k1, k2 = stats.first_reporter(full)
    assert (k1["key"], k1["first_date"], k1["carriers"]) == ("k1", "2025-03-01", 4)
    assert [x["id"] for x in k1["first"]] == ["a1", "b1"]
    assert [(x["id"], x["ts"], x["estimated"]) for x in k1["same_day"]] == [("c1", "2025-03-01T23:59:59Z", True)]
    assert k1["first"][1]["how"] == "hedged" and k1["first"][0]["source"] == "a"
    assert (k2["first_date"], [x["id"] for x in k2["first"]], k2["carriers"]) == ("2025-03-02", ["a2"], 1)


def test_claim_framing_counts(full):
    """Framing counts by how per claim and source, with null how counted as none (Requirement 26.3)."""
    rows = {(r["key"], r["source"]): r for r in stats.claim_framing(full)}
    a = rows[("k1", "a")]
    assert (a["documents"], a["asserted"], a["label"], a["base"]) == (2, 1, 1, 2)
    assert (rows[("k1", "c")]["none"], rows[("k1", "c")]["base"]) == (1, 1)
    assert rows[("k2", "b")]["asserted"] == 1


def test_per_source_figures_and_table(full):
    """Tone, loaded words, unnamed sources and the source table, one row per publishing source
    (Requirements 26.4-26.6)."""
    tone = {r["source"]: r for r in stats.tone_by_source(full)}
    assert (tone["a"]["rated"], tone["a"]["negative"], tone["a"]["positive"]) == (2, 1, 1)
    assert tone["b"]["median_tone"] is None and tone["b"]["rated"] == 0
    loaded = {r["source"]: r for r in stats.loaded_words(full)}
    assert (loaded["a"]["documents_with_loaded"], loaded["a"]["loaded_total"]) == (1, 2)
    unnamed = {r["source"]: r for r in stats.unnamed_sources(full)}
    assert unnamed["b"]["unnamed_total"] == 1
    table = stats.source_table(full)
    assert [r["key"] for r in table] == ["a", "b", "c"]
    a = table[0]
    assert (a["documents"], a["carrying_edges"], a["citations_made"], a["citations_received"]) == (2, 3, 1, 2)
    assert a["pagerank"] == pytest.approx(0.25) and table[2]["pagerank"] is None


def test_timeline_and_regions(full):
    """Per-day sums agree between the source and region timelines; region totals equal the run total, with an
    unknown group (Requirements 26.6, 42.4-42.6)."""
    def per_day(rows):
        out: dict[str, int] = {}
        for r in rows:
            out[r["date"]] = out.get(r["date"], 0) + r["documents"]
        return out
    assert per_day(stats.timeline_daily(full)) == per_day(stats.timeline_region(full)) == {
        "2025-03-01": 3, "2025-03-02": 1}
    regions = stats.region_compare(full)
    assert [r["region"] for r in regions] == ["uk", "unknown", "us"]
    assert sum(r["documents"] for r in regions) == len(DOCS)
    assert sum(r["carrying_edges"] for r in regions) == len(CARRIES)
    assert next(r for r in regions if r["region"] == "uk")["citing_primary"] == 0
    assert [r["key"] for r in stats.region_unknown_sources(full)] == ["c"]


def test_fewer_than_two_regions_and_absent_analyses(store):
    """One region gives no region breakdowns; analyses not run and no event date give empty wrappers
    (Requirements 26.4, 26.5, 42.1, 42.4)."""
    build(store, {"a": None, "b": None}, {"a1": ("a", "2025-03-01", None, False),
                                          "b1": ("b", "2025-03-02", None, False)},
          [("a1", "k1", None)], analyses=())
    assert stats.region_compare(store) == stats.timeline_region(store) == stats.region_unknown_sources(store) == []
    assert stats.tone_by_source(store) == stats.claim_framing(store) == []
    assert stats.loaded_words(store) == stats.unnamed_sources(store) == []
    assert stats.event_split(store) == []
    assert len(stats.source_table(store)) == 2


def test_event_split_sides(full):
    """Before, after and undated sides with estimated dates and first carriers (Requirements 42.1-42.3)."""
    rows = {(r["source"], r["side"]): r for r in stats.event_split(full)}
    assert set(rows) == {("a", "before"), ("a", "after"), ("b", "before"), ("b", "undated"), ("c", "before")}
    assert rows[("c", "before")]["estimated"] == 1
    assert rows[("a", "before")]["first_carriers"] == 1 and rows[("a", "after")]["first_carriers"] == 1
    assert rows[("b", "undated")]["first_carriers"] == 0
    assert rows[("a", "after")]["citations_made"] == 1


dates = st.one_of(st.none(), st.sampled_from(["2025-03-01", "2025-03-02", "2025-03-03"]))


@settings(max_examples=15, deadline=None)
@given(docs=st.lists(st.tuples(st.sampled_from(["a", "b"]), dates, st.booleans()), min_size=1, max_size=8),
       event=st.sampled_from(["2025-03-01", "2025-03-02", "2025-03-04"]))
def test_event_split_covers_each_document_once(docs, event):
    """Every counted document falls on exactly one side of the event date (Requirement 42.2)."""
    with tempfile.TemporaryDirectory() as tmp:
        s = open_store(Path(tmp) / "g.rl")
        try:
            s.ensure_schema()
            build(s, {"a": "uk", "b": "us"},
                  {f"d{i}": (src, date, None, est) for i, (src, date, est) in enumerate(docs)}, event=event)
            rows = stats.event_split(s)
            assert sum(r["documents"] for r in rows) == len(docs)
            assert sum(r["estimated"] for r in rows) == sum(1 for *_, est in docs if est)
            for side in ("before", "after", "undated"):
                want = sum(1 for _, date, _ in docs
                           if (date is None and side == "undated")
                           or (date is not None and (date < event) == (side == "before") and side != "undated"))
                assert sum(r["documents"] for r in rows if r["side"] == side) == want
        finally:
            s.close()


def test_first_reporter_and_event_split_across_time_zones(store):
    """With a window time zone ahead of UTC a document dated 01-02 can carry a UTC time on 01-01; the first
    carriers are taken only from the earliest local date (Requirements 26.1, 26.2, 26.5-26.8)."""
    build(store, {"a": "uk", "b": "us"},
          {"x1": ("a", "2025-01-02", "2025-01-01T23:00:00Z", False), "y1": ("b", "2025-01-01", None, False)},
          [("x1", "k1", "asserted"), ("y1", "k1", "asserted")], event="2025-01-05")
    [k1] = stats.first_reporter(store)
    assert k1["first_date"] == "2025-01-01"
    assert [x["id"] for x in k1["first"]] == ["y1"] and k1["same_day"] == []
    rows = {r["source"]: r["first_carriers"] for r in stats.event_split(store)}
    assert rows == {"a": 0, "b": 1}


def test_tone_agreement(full):
    """Exact and within-one shares over documents scored by all three raters, with the rated count
    (Requirement 22.8)."""
    full.write("set_tone", [
        {"id": "b1", "tone": 0.0, "tone_raters": 3, "tone_spread": 1, "tone_scores": [0, 0, 1]},
        {"id": "c1", "tone": 0.0, "tone_raters": 2, "tone_spread": 2, "tone_scores": [-1, 1, -99]}])
    row = stats.tone_agreement(full)
    assert (row["rated"], row["rated_by_three"]) == (4, 3)
    assert row["exact"] == pytest.approx(2 / 3) and row["within_one"] == pytest.approx(1.0)


def test_tone_agreement_without_three_raters(store):
    """No three-rater documents give null shares; without the tone analysis the wrapper is empty
    (Requirement 22.8)."""
    build(store, {"a": "uk"}, {"a1": ("a", "2025-03-01", None, False)})
    row = stats.tone_agreement(store)
    assert (row["rated"], row["rated_by_three"], row["exact"], row["within_one"]) == (0, 0, None, None)
    build(store, {"a": "uk"}, {"a1": ("a", "2025-03-01", None, False)}, analyses=())
    assert stats.tone_agreement(store) == {}


TONE_FIELDS = {"rated", "median_tone"}
FRAMING_FIELDS = {"carrying_edges", "asserted", "hedged", "denied", "label"}


def test_wrappers_leave_out_analyses_that_did_not_run(store):
    """Without tone and language the region, source and event rows hold no tone or framing fields
    (Requirements 26.4, 26.5, 42.1-42.5)."""
    build(store, SOURCES, DOCS, CARRIES, analyses=(), event="2025-03-02")
    for rows in (stats.region_compare(store), stats.source_table(store), stats.event_split(store)):
        assert rows and all(not (TONE_FIELDS | FRAMING_FIELDS) & set(r) for r in rows)
        assert all("documents" in r for r in rows)
    build(store, SOURCES, DOCS, CARRIES, analyses=("tone",), event="2025-03-02")
    row = stats.source_table(store)[0]
    assert TONE_FIELDS <= set(row) and not FRAMING_FIELDS & set(row)


def test_region_compare_limit_does_not_hide_regions(full):
    """The two-region check counts every region, not only the rows within the limit (Requirement 42.4)."""
    assert [r["region"] for r in stats.region_compare(full, limit=1)] == ["uk"]


def test_empty_region_is_unknown(store):
    """A source whose region is the empty string is grouped as unknown (Requirements 42.4, 42.5)."""
    build(store, {"a": "", "b": "uk"}, {"a1": ("a", "2025-03-01", None, False),
                                        "b1": ("b", "2025-03-01", None, False)})
    assert [r["region"] for r in stats.region_compare(store)] == ["uk", "unknown"]
    assert [r["region"] for r in stats.timeline_region(store)] == ["uk", "unknown"]
    assert [r["key"] for r in stats.region_unknown_sources(store)] == ["a"]


def test_later_statements_wrappers_are_empty_without_statements(store):
    """Without configured statements both later-statement wrappers are empty (Requirements 41.1, 41.6)."""
    build(store, SOURCES, DOCS, CARRIES)
    assert stats.later_statements(store) == stats.later_statements_by_source(store) == []
