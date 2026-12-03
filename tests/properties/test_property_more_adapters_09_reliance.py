"""Property 9: Reliance is a subset of all citations.

Validates: Requirements 10.1, 10.2, 10.3, 10.4, 10.5.
"""

# more-adapters Property 9: Reliance is a subset of all citations

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.collect.rows import document_row
from tracehound.graph.interface import open_store

BIG = 1000
PURPOSES = ("background", "methodology", "result")


@st.composite
def graphs(draw) -> dict:
    """Up to six documents (some counted) and CITES edges between them, each a reference with a random purpose
    (None when unknown) or a link; with ``all_relied`` every edge is a reference for method or results."""
    all_relied = draw(st.booleans())
    counted = draw(st.lists(st.booleans(), min_size=1, max_size=6))
    docs = [(f"d{i}", c) for i, c in enumerate(counted)]
    pairs = [(a, b) for a, _ in docs for b, _ in docs if a != b]
    chosen = draw(st.lists(st.sampled_from(pairs), max_size=12, unique=True)) if pairs else []
    if all_relied:
        purpose = st.lists(st.sampled_from(PURPOSES), min_size=1, unique=True).filter(
            lambda p: "methodology" in p or "result" in p).map(sorted)
        edges = [(a, b, "reference", draw(purpose)) for a, b in chosen]
    else:
        purpose = st.none() | st.lists(st.sampled_from(PURPOSES), unique=True).map(sorted)
        edges = [(a, b, draw(st.sampled_from(("reference", "link"))), draw(purpose)) for a, b in chosen]
    return {"docs": docs, "edges": edges, "all_relied": all_relied}


@settings(deadline=None)
@given(graph=graphs())
def test_reliance_rows_are_within_all_citation_rows(graph):
    """For every document, reliance_upstream reaches only nodes that upstream reaches, and reliance_reach counts
    are at most the reach counts on the same base; when every citation is a reference for method or results the
    rows are equal (Requirements 10.1-10.5)."""
    with tempfile.TemporaryDirectory() as tmp:
        store = open_store(Path(tmp) / "graph.rl")
        try:
            store.ensure_schema()
            store.write("upsert_documents", [document_row(id=d, status="ok", counted=c, type="paper", generation=1)
                                             for d, c in graph["docs"]])
            store.write("upsert_cites_doc", [{"from_id": a, "to_id": b, "kind": k, "resolution": "url",
                                              "evidence": None, "count": 1, "sentence_indexes": [], "later": False}
                                             for a, b, k, _ in graph["edges"]])
            store.write("set_cites_purpose", [{"from_id": a, "to_id": b, "purpose": p, "influential": False,
                                               "contexts": []}
                                              for a, b, k, p in graph["edges"] if k == "reference" and p is not None])
            reach = {r["id"]: r for r in store.read("reach", {"limit": BIG})}
            relied = {r["id"]: r for r in store.read("reliance_reach", {"limit": BIG})}
            assert set(relied) == set(reach)
            for d, r in relied.items():
                assert r["others"] == reach[d]["others"], d
                assert r["direct"] <= reach[d]["direct"] and r["total"] <= reach[d]["total"], d
            for d, _ in graph["docs"]:
                up = store.read("upstream", {"id": d, "limit": BIG})
                up_r = store.read("reliance_upstream", {"id": d, "limit": BIG})
                assert {r["node"] for r in up_r} <= {r["node"] for r in up}, d
                if graph["all_relied"]:
                    assert up_r == up, d
            if graph["all_relied"]:
                assert store.read("reliance_reach", {"limit": BIG}) == store.read("reach", {"limit": BIG})
        finally:
            store.close()
