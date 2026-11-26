"""Property 13: PageRank computed in the store matches networkx on the member graph, and scores sum to 1.

Validates: Requirements 19.1, 19.2, 19.3.
"""

# tracehound-v1 Property 13: PageRank matches networkx

from __future__ import annotations

import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import networkx as nx
from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.analyse.rank import NO_LIMIT, pagerank
from tracehound.collect.rows import document_row
from tracehound.graph.interface import GraphStore, open_store

KINDS = ("link", "credit", "first_credit", "reference")
ITERATIONS = 5000
TOLERANCE = 1e-12


@st.composite
def citation_graphs(draw) -> dict:
    """Counted and uncounted documents, sources, multi-kind CITES edges with counts, self-loops and dangling nodes."""
    counted = draw(st.lists(st.booleans(), min_size=1, max_size=8))
    docs = [(f"d{i}", c) for i, c in enumerate(counted)]
    sources = [f"s{i}" for i in range(draw(st.integers(0, 3)))]
    targets = [("doc", d) for d, _ in docs] + [("source", s) for s in sources]
    keys = [(d, t, k) for d, _ in docs for t in targets for k in KINDS]
    chosen = draw(st.lists(st.sampled_from(keys), max_size=20, unique=True)) if keys else []
    edges = [(d, t, k, draw(st.integers(1, 5))) for d, t, k in chosen]
    published = draw(st.lists(st.tuples(st.sampled_from(sources), st.sampled_from([d for d, _ in docs])),
                              max_size=6, unique=True)) if sources else []
    return {"docs": docs, "sources": sources, "edges": edges, "published": published}


def _edge_row(frm: str, kind: str, count: int) -> dict:
    return {"from_id": frm, "kind": kind, "count": count, "resolution": "url", "evidence": None,
            "sentence_indexes": [], "later": False}


def load(store: GraphStore, graph: dict) -> None:
    """Load a generated graph through the real upsert queries."""
    store.write("upsert_sources", [{"key": s, "name": s, "in_corpus": True} for s in graph["sources"]])
    store.write("upsert_documents", [
        document_row(id=d, status="ok" if c else "reference", counted=c, type="story", generation=1)
        for d, c in graph["docs"]])
    store.write("upsert_published", [{"source_key": s, "document_id": d} for s, d in graph["published"]])
    store.write("upsert_cites_doc", [_edge_row(f, k, n) | {"to_id": t[1]}
                                     for f, t, k, n in graph["edges"] if t[0] == "doc"])
    store.write("upsert_cites_source", [_edge_row(f, k, n) | {"to_key": t[1]}
                                        for f, t, k, n in graph["edges"] if t[0] == "source"])


def member_graph(graph: dict, *, weighted: bool = True) -> nx.DiGraph:
    """The member graph built in Python: counted documents plus everything they cite; summed counts as weights."""
    counted = {d for d, c in graph["docs"] if c}
    members = counted | {t[1] for f, t, _, _ in graph["edges"] if f in counted}
    g = nx.DiGraph()
    g.add_nodes_from(sorted(members))
    for f, t, _, n in graph["edges"]:
        if f in members and t[1] in members and f != t[1]:
            old = g.get_edge_data(f, t[1], {"weight": 0})["weight"]
            g.add_edge(f, t[1], weight=old + n if weighted else 1)
    return g


def reference(graph: dict, *, damping: float = 0.85, weighted: bool = True) -> dict[str, float]:
    g = member_graph(graph, weighted=weighted)
    if not g:
        return {}
    return nx.pagerank(g, alpha=damping, weight="weight", tol=1e-15, max_iter=100_000)


def scores(store: GraphStore, column: str = "pagerank") -> dict[str, float]:
    return {r["key"]: r[column] for r in store.read("pagerank_scores", {"limit": NO_LIMIT})
            if r[column] is not None}


@contextmanager
def temp_store() -> Iterator[GraphStore]:
    with tempfile.TemporaryDirectory() as tmp:
        store = open_store(Path(tmp) / "graph.rl")
        try:
            store.ensure_schema()
            yield store
        finally:
            store.close()


@settings(max_examples=100, deadline=None)
@given(graph=citation_graphs())
def test_pagerank_matches_networkx(graph):
    """Main PageRank over the members matches networkx within 1e-6 per node and sums to 1 within 1e-9
    (Requirements 19.1, 19.2, 19.3)."""
    with temp_store() as store:
        load(store, graph)
        result = pagerank(store, max_iterations=ITERATIONS, tolerance=TOLERANCE)
        got = scores(store)
    expected = reference(graph)
    assert result.converged and result.node_count == len(expected)
    assert set(got) == set(expected)
    for key, value in expected.items():
        assert abs(got[key] - value) <= 1e-6, (key, got[key], value)
    if expected:
        assert abs(sum(got.values()) - 1.0) <= 1e-9
