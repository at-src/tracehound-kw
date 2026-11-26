"""Citation graph layout and graph view (Requirements 28.5, 40.1-40.9; Property 52)."""

from __future__ import annotations

import random
import re
from pathlib import Path

import pytest

from tests.unit.report.graphs import build
from tracehound.graph.interface import open_store
from tracehound.report import layout

SITE = Path(__file__).resolve().parents[3] / "src" / "tracehound" / "report" / "site"
NODES = ["a", "b", "c", "d", "e", "f"]
EDGES = [("a", "b", 3), ("b", "c", 1), ("c", "a", 2), ("d", "a", 5), ("e", "f", 1), ("f", "f", 2)]


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "g.rl")
    yield s
    s.close()


def test_layout_is_independent_of_input_order_and_stays_inside():
    """The same nodes, edges and seed in any order give identical positions, inside the area and rounded to one
    decimal (Requirement 40.1)."""
    first = layout.layout(NODES, EDGES, seed="s1", iterations=60)
    rng = random.Random(7)
    for _ in range(3):
        nodes, edges = NODES[:], EDGES[:]
        rng.shuffle(nodes)
        rng.shuffle(edges)
        assert layout.layout(nodes, edges, seed="s1", iterations=60) == first
    assert set(first) == set(NODES)
    for x, y in first.values():
        assert 0 <= x <= layout.WIDTH and 0 <= y <= layout.HEIGHT
        assert round(x, 1) == x and round(y, 1) == y
    assert layout.layout(NODES, EDGES, seed="s2", iterations=60) != first
    assert layout.layout([], [], seed="s") == {}


def test_edge_width_grows_with_documents():
    """Edge width is 1 + log2(1 + documents): equal for equal counts and increasing with the count
    (Requirement 40.3)."""
    widths = [layout.edge_width(n) for n in range(0, 50)]
    assert widths[0] == 1.0 and layout.edge_width(3) == layout.edge_width(3) == 3.0
    assert all(a < b for a, b in zip(widths, widths[1:]))


def _graph(store, analyses):
    docs = {"a1": {"source": "a"}, "a2": {"source": "a"}, "a3": {"source": "a", "counted": False},
            "b1": {"source": "b"}, "c1": {"source": "c"}, "p1": {"source": "gov", "type": "primary",
                                                                  "counted": False}}
    build(store, sources={"a": "uk", "b": "us", "c": None, "gov": None}, docs=docs, analyses=analyses,
          cites=[("a1", "b1"), ("a2", "b1"), ("a3", "b1"), ("a1", "p1"), ("c1", "a1")])
    store.write("upsert_sources", [{"key": "wire", "in_corpus": False, "name": "Wire", "region": None,
                                    "kind": "outlet", "access_status": None, "access_note": None}])
    store.write("upsert_cites_source", [{"from_id": d, "to_key": "wire", "kind": k, "resolution": "name",
                                         "evidence": "e", "count": 1, "sentence_indexes": [], "later": False}
                                        for d, k in (("a1", "credit"), ("a1", "first_credit"), ("b1", "credit"))])
    store.write("set_language_counts", [{"id": i, "loaded_words": "{}", "loaded_words_total": 0,
                                         "unnamed_sources": n} for i, n in (("a1", 2), ("a2", 1), ("b1", 0))])


@pytest.mark.parametrize("language", [True, False])
def test_graph_view_edges_nodes_and_legend(store, language):
    """Edges count distinct counted citing documents per source and cited node; nodes have kinds, positions and
    PageRank; the legend lists the kinds present and one colour per in-corpus region; the unnamed placeholder
    appears only when language ran (Requirements 28.5, 40.1-40.9; Property 52)."""
    _graph(store, ["citations", "language"] if language else ["citations"])
    view = layout.build_graph_view(store, "a1", iterations=30)
    edges = {(e["from"], e["to"]): e for e in view["edges"]}
    assert edges[("a", "b")]["documents"] == 2  # a3 is not counted
    assert edges[("a", "wire")]["documents"] == 1
    assert edges[("a", "wire")]["kinds"] == ["credit", "first_credit"]
    assert edges[("a", "p1")]["documents"] == 1
    assert edges[("c", "a")]["documents"] == 1
    assert edges[("b", "wire")]["documents"] == 1
    assert edges[("a", "b")]["width"] == pytest.approx(layout.edge_width(2), abs=1e-3)
    kinds = {n["id"]: n["kind"] for n in view["nodes"]}
    assert kinds["a"] == kinds["b"] == kinds["c"] == "in_corpus"
    assert kinds["wire"] == "outside" and kinds["p1"] == "primary" and "gov" not in kinds
    assert [n["id"] for n in view["nodes"]] == sorted(kinds)
    assert {n["id"]: n["documents"] for n in view["nodes"]}["a"] == 2
    assert all(0 <= n["x"] <= view["width"] and 0 <= n["y"] <= view["height"] for n in view["nodes"])
    regions = view["legend"]["regions"]
    assert [r["region"] for r in regions] == ["uk", "us", None]
    assert len({r["colour"] for r in regions}) == 3
    legend_kinds = [k["kind"] for k in view["legend"]["kinds"]]
    if language:
        assert kinds["unnamed"] == "unnamed"
        assert edges[("a", "unnamed")]["documents"] == 2 and ("b", "unnamed") not in edges
        assert legend_kinds == ["in_corpus", "outside", "primary", "unnamed"]
    else:
        assert "unnamed" not in kinds and legend_kinds == ["in_corpus", "outside", "primary"]
    assert {k["kind"]: k["shape"] for k in view["legend"]["kinds"]}["primary"] == "diamond"
    assert layout.build_graph_view(store, "a1", iterations=30) == view


def test_graph_js_has_no_inner_html_and_no_external_urls():
    """graph.js builds every element with createElementNS/textContent and loads nothing from the network
    (Requirements 40.1, 40.8)."""
    source = (SITE / "graph.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source and "outerHTML" not in source and "insertAdjacentHTML" not in source
    urls = set(re.findall(r"""https?://[^\s'"`)]+""", source))
    assert urls <= {"http://www.w3.org/2000/svg"}
    assert "window.TracehoundGraph" in source
