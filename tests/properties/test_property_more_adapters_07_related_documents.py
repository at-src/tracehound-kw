"""Property 7: Related-document counts match the graph.

Validates: Requirements 8.1, 8.2, 8.4.
"""

# more-adapters Property 7: Related-document counts match the graph

from __future__ import annotations

import tempfile
from collections import defaultdict
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.collect.rows import document_row
from tracehound.graph.interface import open_store

BIG = 1000


@st.composite
def graphs(draw) -> dict:
    """Up to six documents (some counted), up to three sources, and CITES edges between them."""
    counted = draw(st.lists(st.booleans(), min_size=1, max_size=6))
    docs = [(f"d{i}", c) for i, c in enumerate(counted)]
    sources = [f"s{i}" for i in range(draw(st.integers(0, 3)))]
    targets = [("doc", d) for d, _ in docs] + [("source", s) for s in sources]
    pairs = [(d, t) for d, _ in docs for t in targets if t[1] != d]
    edges = draw(st.lists(st.sampled_from(pairs), max_size=14, unique=True)) if pairs else []
    return {"docs": docs, "sources": sources, "edges": edges}


def _edge(frm: str) -> dict:
    return {"from_id": frm, "kind": "link", "count": 1, "resolution": "url", "evidence": None,
            "sentence_indexes": [], "later": False}


def expected(graph: dict) -> tuple[dict, dict]:
    """Rows of both queries for every document, computed from the edge list."""
    counted = {d for d, c in graph["docs"] if c}
    out: dict[str, set[str]] = defaultdict(set)
    for f, t in graph["edges"]:
        out[f].add(t[1])
    shared, together = {}, {}
    for d, _ in graph["docs"]:
        rows = []
        for o in sorted(counted - {d}):
            items = sorted(out[d] & out[o])
            if items:
                rows.append({"id": o, "shared": len(items), "items": items})
        shared[d] = sorted(rows, key=lambda r: (-r["shared"], r["id"]))
        doc_ids = {x for x, _ in graph["docs"]}
        by_other: dict[str, set[str]] = defaultdict(set)
        for c in counted:
            if d in out[c]:
                for o in out[c] & doc_ids - {d}:
                    by_other[o].add(c)
        rows = [{"id": o, "together": len(cs), "citing": sorted(cs)} for o, cs in by_other.items()]
        together[d] = sorted(rows, key=lambda r: (-r["together"], r["id"]))
    return shared, together


@settings(deadline=None)
@given(graph=graphs())
def test_related_rows_match_edge_list(graph):
    """shared_references and co_cited give, for each document, the ids, counts and sorted ids computed from the
    CITES edges (Requirements 8.1, 8.2, 8.4)."""
    want_shared, want_together = expected(graph)
    with tempfile.TemporaryDirectory() as tmp:
        store = open_store(Path(tmp) / "graph.rl")
        try:
            store.ensure_schema()
            store.write("upsert_sources", [{"key": s, "name": s, "in_corpus": True} for s in graph["sources"]])
            store.write("upsert_documents", [document_row(id=d, status="ok", counted=c, type="story", generation=1)
                                             for d, c in graph["docs"]])
            store.write("upsert_cites_doc", [_edge(f) | {"to_id": t[1]} for f, t in graph["edges"] if t[0] == "doc"])
            store.write("upsert_cites_source", [_edge(f) | {"to_key": t[1]}
                                                for f, t in graph["edges"] if t[0] == "source"])
            for d, _ in graph["docs"]:
                assert store.read("shared_references", {"id": d, "limit": BIG}) == want_shared[d], d
                assert store.read("co_cited", {"id": d, "limit": BIG}) == want_together[d], d
        finally:
            store.close()
