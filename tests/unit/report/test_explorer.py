"""The explorer's query bundle and its in-memory copy of graph.json (Requirements 31.1-31.7)."""

from __future__ import annotations

import json

import pytest

from tracehound.graph.interface import list_queries, open_memory_store, open_store
from tracehound.report import explorer
from tracehound.report.export import build_graph

from .graphs import build

LIMIT = 1000

DOCS = {
    "a1": {"source": "alpha", "date": "2025-03-02", "summary": "First.", "tone": 1},
    "b1": {"source": "beta", "date": "2025-03-03", "summary": "Second.", "tone": -1},
    "c1": {"source": "gamma", "date": "2025-03-03", "summary": "Third."},
    "c2": {"source": "gamma", "date": "2025-03-05", "summary": "Fourth.", "estimated": True},
}


def _graph_file(tmp_path):
    path = tmp_path / "run.rl"
    store = open_store(path)
    try:
        build(store, sources={"alpha": "north", "beta": "south", "gamma": "north"}, docs=DOCS,
              carries=[("a1", "k1", "asserted"), ("b1", "k1", "hedged"), ("c1", "k2", "label"),
                       ("c2", "k1", "denied")],
              cites=[("b1", "a1"), ("c1", "b1"), ("c2", "c1"), ("c2", "a1")],
              statements=[{"key": "st1", "label": "board statement", "date": "2025-03-04"}],
              mentions=[("c2", "st1", "phrase")],
              texts={"a1": "full text a1"}, sentences={"a1": "sentence a1"})
    finally:
        store.close()
    return path


def _params(name: str) -> dict | None:
    info = {q.name: q for q in list_queries()}[name]
    values = {"limit": LIMIT, "id": "a1", "from": "c2", "to": "a1"}
    if not info.params:
        return None
    return {p: values[p] for p in info.params}


def test_saved_queries_on_the_copy_return_the_same_rows_as_on_the_rl_file(tmp_path):
    """Property 27: graph.json loaded into an in-memory store with the explorer's loading statements gives the
    same rows for every saved explorer query as the .rl file (Requirements 31.1-31.7)."""
    path = _graph_file(tmp_path)
    original = open_store(path, read_only=True)
    try:
        graph = json.loads(json.dumps(build_graph(original, "demo-g0001")))
        expected = {name: original.read(name, _params(name)) for name in explorer.EXPLORER_QUERIES}
    finally:
        original.close()

    copy = open_memory_store()
    try:
        counts = explorer.load_graph(copy, graph, batch_size=2)
        assert counts.nodes == len(graph["nodes"])
        assert counts.relationships == len(graph["relationships"])
        assert counts.skipped == 0
        for name in explorer.EXPLORER_QUERIES:
            assert copy.read(name, _params(name)) == expected[name], name
        assert copy.read("graph_nodes") == json.loads(json.dumps(_reread(path, "graph_nodes")))
    finally:
        copy.close()
    assert any(expected[name] for name in ("upstream", "downstream", "first_reporter", "shortest_path"))


def _reread(path, name):
    store = open_store(path, read_only=True)
    try:
        return store.read(name)
    finally:
        store.close()


def test_relationships_with_no_loader_are_counted_as_skipped():
    """A relationship between labels with no loading statement is counted, not loaded (Requirements 31.1-31.7)."""
    graph = {"nodes": [{"label": "Claim", "key": "k", "properties": {"key": "k"}}],
             "relationships": [{"type": "X", "from_label": "Claim", "from_key": "k", "to_label": "Claim",
                                "to_key": "k", "properties": {}},
                               {"type": "CARRIES", "from_label": "Document", "from_key": "missing",
                                "to_label": "Claim", "to_key": "k", "properties": {}}]}
    store = open_memory_store()
    try:
        counts = explorer.load_graph(store, graph)
    finally:
        store.close()
    assert (counts.nodes, counts.relationships, counts.skipped) == (1, 0, 2)


def test_copy_saved_queries_writes_the_exact_query_texts(tmp_path):
    """explorer-queries.json holds the saved read queries, the loaders and the schema for exported labels only,
    each as the exact file text (Requirements 31.1-31.7)."""
    path = explorer.copy_saved_queries(tmp_path / "report")
    bundle = json.loads(path.read_text(encoding="utf-8"))
    from tracehound.graph.interface import load_query

    assert [q["name"] for q in bundle["saved"]] == list(explorer.EXPLORER_QUERIES)
    for query in bundle["saved"]:
        assert query["text"] == load_query(query["name"])
        assert ":Text" not in query["text"] and ":Sentence" not in query["text"]
    assert bundle["nodes"]["text"] == load_query("explorer_load_nodes")
    assert {(r["from"], r["to"]) for r in bundle["relationships"]} == set(explorer.REL_LOADERS)
    schema_text = " ".join(s["text"] for s in bundle["schema"])
    assert "Document" in schema_text and "Sentence" not in schema_text and ":Text)" not in schema_text


def test_explorer_page_states_it_needs_serve_and_renders_with_text_content():
    """The explorer page names tracehound serve; results go through textContent, never innerHTML, and only the
    worker loads the engine (Requirements 31.1-31.7)."""
    from importlib import resources

    site = resources.files("tracehound.report").joinpath("site")
    html = site.joinpath("explorer.html").read_text(encoding="utf-8")
    page = site.joinpath("explorer.js").read_text(encoding="utf-8")
    worker = site.joinpath("worker.js").read_text(encoding="utf-8")
    assert "tracehound serve" in html
    assert "innerHTML" not in page and "innerHTML" not in worker
    assert "vendor/relate" not in page and "vendor/relate" not in html
    assert '{ type: "module" }' in page and "worker.terminate()" in page
    assert "new relate.RelateDb()" in worker and "isWasmTrap" in worker
    others = [p for p in site.iterdir() if p.name.endswith((".html", ".js", ".css"))
              and p.name not in ("explorer.html", "explorer.js", "worker.js")]
    for other in others:
        assert "vendor/relate" not in other.read_text(encoding="utf-8"), other.name


@pytest.mark.parametrize("name", explorer.EXPLORER_QUERIES)
def test_explorer_queries_are_read_queries(name):
    """Every saved explorer query is a read query (Requirements 31.1-31.7)."""
    assert {q.name: q.mode for q in list_queries()}[name] == "read"
