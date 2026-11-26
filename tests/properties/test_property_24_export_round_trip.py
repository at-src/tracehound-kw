"""Property 24: export round trip.

For any small graph, exporting it and reading ``report.json`` back with
``read_report`` gives the same figures as the saved queries the report names,
every finding's figure is a row of its query, and exporting the same graph
file twice writes byte-identical files.

Validates: Requirements 27.4, 27.8.
"""

# tracehound-v1 Property 24: Export round trip

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tests.unit.report.graphs import NOUNS, SETTINGS, build
from tracehound.graph.interface import open_store
from tracehound.report import export

ADDED = {"small_bases"}   # keys the export adds to rows of worded sections


@st.composite
def graphs(draw):
    keys = ["a", "b", "c"][: draw(st.integers(1, 3))]
    sources = {k: draw(st.sampled_from(["uk", "us", None])) for k in keys}
    n = draw(st.integers(1, 6))
    docs = {}
    for i in range(n):
        docs[f"d{i}"] = {"source": draw(st.sampled_from(keys)),
                         "date": draw(st.sampled_from([None, "2025-03-01", "2025-03-02", "2025-03-03"])),
                         "tone": draw(st.sampled_from([None, -1, 0, 1])),
                         "text_status": draw(st.sampled_from(["full", "partial", None])),
                         "summary": draw(st.sampled_from([None, "a b c d e f g h"]))}
    ids = sorted(docs)
    cites = sorted(draw(st.sets(st.tuples(st.sampled_from(ids), st.sampled_from(ids)), max_size=6)))
    cites = [(a, b) for a, b in cites if a != b]
    carries = sorted({(d, c, draw(st.sampled_from(["asserted", "hedged", "denied", "label"])))
                      for d, c in draw(st.sets(st.tuples(st.sampled_from(ids), st.sampled_from(["k1", "k2"])),
                                               max_size=8))})
    event = draw(st.sampled_from([None, "2025-03-02"]))
    return {"sources": sources, "docs": docs, "cites": cites, "carries": carries, "event": event}


def _subset(row, expected):
    return {k: v for k, v in row.items() if k in expected}


@settings(deadline=None)
@given(graph=graphs())
def test_export_round_trip(graph):
    """read_report gives the saved queries' rows and the findings' figures; two exports are byte-identical
    (Requirements 27.4, 27.8)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "g.rl"
        store = open_store(path)
        try:
            build(store, **graph)
        finally:
            store.close()
        store = open_store(path, read_only=True)
        try:
            first = export.export_run(store, root / "one", settings=SETTINGS, nouns=NOUNS, graph_file=path)
            export.export_run(store, root / "two", settings=SETTINGS, nouns=NOUNS, graph_file=path)
            report = export.read_report(root / "one" / "report.json")
            assert report == export._normal(first.report)  # noqa: SLF001
            for key in report["section_order"]:
                section = report["sections"][key]
                for part in [section, *section["parts"].values()]:
                    expected = export._normal(export.read_part(store, part["query"], part["params"]))  # noqa: SLF001
                    if key == "documents":
                        drop = {"summary", "reader"}
                        assert [{k: v for k, v in r.items() if k not in drop} for r in part["rows"]] == [
                            {k: v for k, v in r.items() if k not in drop} for r in expected]
                    else:
                        assert [{k: v for k, v in r.items() if k not in ADDED} for r in part["rows"]] == expected
            for finding in report["findings"]:
                for figure in finding["figures"].values():
                    if str(figure["field"]).startswith("@"):
                        continue
                    rows = export.read_part(store, figure["query"], figure["params"])
                    value = figure.get("count", figure.get("value"))
                    assert any(r.get(figure["field"]) == value and
                               (figure["base_field"] is None or r.get(figure["base_field"]) == figure["base"])
                               for r in rows), (finding["key"], figure)
            graph_json = json.loads(
                (root / "one" / "graph.json").read_text(encoding="utf-8"))
            assert graph_json["nodes"] == export._normal(export.build_graph(store, None)["nodes"])  # noqa: SLF001
        finally:
            store.close()
        for name in ("report.json", "graph.json"):
            assert (root / "one" / name).read_bytes() == (root / "two" / name).read_bytes(), name
