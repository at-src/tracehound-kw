"""The completeness record and its funnel identities (Requirements 4.5, 4.6, 12.1-12.8)."""

from __future__ import annotations

import json

import pytest

from tracehound.collect.completeness import Completeness, graph_rows, merge_records
from tracehound.collect.records import MethodReport
from tracehound.graph.interface import open_store


def _good(**over) -> Completeness:
    rec = Completeness(source="alpha", listed=10, skipped_window=3, skipped_window_after_extraction=1,
                       skipped_prefilter=1, skipped_cap=1, skipped_known=1, attempted=5,
                       unreadable={"paywall": 1}, extracted=4, not_relevant=1, copies=1, read_full=1,
                       read_partial=0, read_archived=1, found_by={"listing": 1},
                       methods=[MethodReport("sitemap", 1, 0, 10, 5)], access_status="open")
    for key, value in over.items():
        setattr(rec, key, value)
    return rec


@pytest.mark.parametrize("over, broken", [
    ({}, None),
    ({"listed": 11}, "listed =="),
    ({"skipped_window_after_extraction": 2, "not_relevant": 0}, "listed =="),
    ({"unreadable": {"paywall": 2}}, "attempted =="),
    ({"copies": 2}, "extracted =="),
    ({"read_archived": 2}, "read_archived <="),
])
def test_check_names_the_broken_identity(over, broken):
    """check() passes when every funnel identity holds and names the identity that fails (Requirement 12.2)."""
    rec = _good(**over)
    if broken is None:
        rec.check()
    else:
        with pytest.raises(AssertionError, match=broken):
            rec.check()


def test_round_trip_and_cumulative_graph_counts(tmp_path):
    """Records survive JSON; the graph keeps the sum over generations, and writing the same generation
    again leaves it unchanged (Requirements 12.6, 12.7)."""
    rec = _good()
    assert Completeness.from_dict(json.loads(json.dumps(rec.as_dict()))) == rec

    store = open_store(tmp_path / "g.rl")
    try:
        store.ensure_schema()
        store.write("upsert_sources", [{"key": "alpha", "name": "Alpha", "region": None, "kind": "desk",
                                        "in_corpus": True, "access_status": "open", "access_note": None}])
        records: dict = {}
        for generation, new in ((1, rec), (1, rec), (2, _good(unreadable={"robots": 1}))):
            store.write("set_completeness", graph_rows(records, generation, {"alpha": new}))
            records = merge_records(records, generation, {"alpha": new})
        node = {k: v for k, v in store.read("graph_nodes")[0]["properties"]}
    finally:
        store.close()
    assert node["listed"] == 20 and node["read_full"] == 2 and node["unreadable"] == 2
    assert json.loads(node["unreadable_reasons"]) == {"paywall": 1, "robots": 1}
    assert json.loads(node["discovery"])[0]["method"] == "sitemap"
