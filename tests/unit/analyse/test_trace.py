"""Traversal queries and the ``trace`` subcommand (Requirements 1.10, 1.16, 12.5, 18.1-18.11, 46.7)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import networkx as nx
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.cli import main
from tracehound.collect.rows import document_row
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path

MAX_HOPS = 6


def _source(key, in_corpus=True):
    return {"key": key, "in_corpus": in_corpus, "name": key, "region": None, "kind": None,
            "access_status": None, "access_note": None}


def _edge(a, kind="link", later=False):
    return {"from_id": a, "kind": kind, "resolution": "url", "evidence": "e", "count": 1,
            "sentence_indexes": [], "later": later}


def build(store, docs, edges, source_edges=(), later=()):
    """Write documents ``{id: (counted, date)}``, Document edges ``(a, b)`` and Source edges ``(a, key)``.

    Every document is published by source ``src``; ``later`` names Document edges marked as later.
    """
    keys = sorted({"src", *(k for _, k in source_edges)})
    store.write("upsert_sources", [_source(k, k == "src") for k in keys])
    store.write("upsert_documents", [
        document_row(id=i, status="ok" if counted else "reference", counted=counted, date=date, headline=f"H {i}",
                     url=f"https://alpha.test/{i}", canonical_url=f"https://alpha.test/{i}", copies=0,
                     copy_urls=[f"https://beta.test/copy/{i}"])
        for i, (counted, date) in sorted(docs.items())])
    store.write("upsert_published", [{"source_key": "src", "document_id": i} for i in sorted(docs)])
    store.write("upsert_cites_doc", [_edge(a, later=(a, b) in later) | {"to_id": b} for a, b in edges])
    store.write("upsert_cites_source", [_edge(a) | {"to_key": k} for a, k in source_edges])


def within_hops(graph, start):
    """Shortest hop count from ``start`` to every node networkx reaches within MAX_HOPS, ``start`` excluded."""
    depth = dict(nx.single_source_shortest_path_length(graph, start, cutoff=MAX_HOPS))
    del depth[start]
    return depth


# A chain h0 -> ... -> h7 (7 hops), a diamond d1 -> {d2, d3} -> d4, a cycle c1 -> c2 -> c3 -> c1,
# a later edge d2 -> d4, a source end point d4 -> wire and a primary (not counted) document p1.
DOCS = {**{f"h{i}": (True, f"2025-03-{i + 1:02d}") for i in range(8)},
        "d1": (True, "2025-03-05"), "d2": (True, "2025-03-04"), "d3": (True, "2025-03-03"),
        "d4": (True, "2025-03-02"), "p1": (False, "2025-03-01"),
        "c1": (True, "2025-03-01"), "c2": (True, "2025-03-02"), "c3": (True, "2025-03-03")}
EDGES = ([(f"h{i}", f"h{i + 1}") for i in range(7)]
         + [("d1", "d2"), ("d1", "d3"), ("d2", "d4"), ("d3", "d4"), ("p1", "d4"), ("d4", "p1")]
         + [("c1", "c2"), ("c2", "c3"), ("c3", "c1")])
SOURCE_EDGES = [("d4", "wire")]
LATER = {("d2", "d4")}


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "g.rl")
    s.ensure_schema()
    build(s, DOCS, EDGES, SOURCE_EDGES, LATER)
    yield s
    s.close()


def test_upstream_depths_later_and_end_points(store):
    """Upstream rows carry the shortest depth, the later flag and end points; a cycle terminates and its start is
    excluded (Requirements 18.1, 18.2, 18.5)."""
    rows = store.read("upstream", {"id": "d1", "limit": 50})
    assert [(r["node"], r["label"], r["depth"], r["via_later"], r["end_point"]) for r in rows] == [
        ("d3", "Document", 1, False, False), ("d2", "Document", 1, False, False),
        ("d4", "Document", 2, True, False), ("p1", "Document", 3, True, False),
        ("wire", "Source", 3, True, True)]
    assert rows[-1]["source"] == "wire" and rows[0]["source"] == "src"
    cycle = store.read("upstream", {"id": "c1", "limit": 50})
    assert [(r["node"], r["depth"]) for r in cycle] == [("c2", 1), ("c3", 2)]


def test_downstream_counted_only_and_hop_bound(store):
    """Downstream lists counted documents only, and a document 7 hops away is excluded (Requirements 18.3, 18.4)."""
    rows = store.read("downstream", {"id": "d4", "limit": 50})
    assert [(r["id"], r["depth"]) for r in rows] == [("d3", 1), ("d2", 1), ("d1", 2)]
    chain = store.read("downstream", {"id": "h7", "limit": 50})
    assert [r["id"] for r in chain] == [f"h{i}" for i in range(6, 0, -1)]
    assert store.read("reach_of", {"id": "h7"}) == [{"id": "h7", "direct": 1, "total": 6}]
    assert [r["node"] for r in store.read("upstream", {"id": "h0", "limit": 50})] == [f"h{i}" for i in range(1, 7)]


def test_shortest_path_and_no_path(store):
    """A shortest path names its nodes and kinds; an unreachable or 7-hop target gives no row (Requirement 18.7)."""
    assert store.read("shortest_path", {"from": "d1", "to": "wire"})[0]["hops"] == 3
    assert store.read("shortest_path", {"from": "h0", "to": "h6"}) == [
        {"nodes": [f"h{i}" for i in range(7)], "kinds": ["link"] * 6, "hops": 6}]
    assert store.read("shortest_path", {"from": "h0", "to": "h7"}) == []
    assert store.read("shortest_path", {"from": "d4", "to": "d1"}) == []


def test_claim_queries_return_no_rows_without_claims(store):
    """claim_reach and origin return no rows before claims exist (Requirements 18.8, 18.9)."""
    assert store.read("claim_reach", {"limit": 10}) == []
    assert store.read("origin", {"limit": 10}) == []


def test_self_loop_citation_is_not_written(store):
    """A CITES row from a document to itself is refused, so the CITES count is unchanged (Requirements 17.6-17.9)."""
    def cites():
        return sum(1 for r in store.read("graph_relationships") if r["type"] == "CITES")

    before = cites()
    store.write("upsert_cites_doc", [_edge("d1", kind="reference") | {"to_id": "d1"}])
    assert cites() == before


@st.composite
def graphs(draw):
    n = draw(st.integers(1, 8))
    ids = [f"n{i}" for i in range(n)]
    docs = {i: (draw(st.booleans()), f"2025-03-{k + 1:02d}") for k, i in enumerate(ids)}
    pairs = st.tuples(st.sampled_from(ids), st.sampled_from(ids))
    edges = sorted(set(draw(st.lists(pairs, max_size=12))))
    sources = sorted(set(draw(st.lists(st.tuples(st.sampled_from(ids), st.sampled_from(["s1", "s2"])),
                                       max_size=3))))
    return docs, edges, sources


@settings(max_examples=100, deadline=None)
@given(graph=graphs())
def test_traversal_matches_networkx(graph):
    """upstream, downstream, reach and reach_of equal networkx shortest path lengths over the same edges within
    6 hops (Requirements 18.1-18.6, 46.7)."""
    docs, edges, sources = graph
    counted = {i for i, (c, _) in docs.items() if c}
    forward = nx.DiGraph()
    forward.add_nodes_from(docs)
    forward.add_edges_from(list(edges) + list(sources))
    backward = nx.DiGraph()
    backward.add_nodes_from(docs)
    backward.add_edges_from((b, a) for a, b in edges)
    with tempfile.TemporaryDirectory() as tmp:
        s = open_store(Path(tmp) / "g.rl")
        try:
            s.ensure_schema()
            build(s, docs, edges, sources)
            reach = {r["id"]: (r["direct"], r["total"]) for r in s.read("reach", {"limit": 100})}
            for d in docs:
                up = {r["node"]: r["depth"] for r in s.read("upstream", {"id": d, "limit": 100})}
                assert up == within_hops(forward, d)
                down_expected = {k: v for k, v in within_hops(backward, d).items() if k in counted}
                down = {r["id"]: r["depth"] for r in s.read("downstream", {"id": d, "limit": 100})}
                assert down == down_expected
                direct = len({a for a, b in edges if b == d and a != d and a in counted})
                assert s.read("reach_of", {"id": d}) == [{"id": d, "direct": direct, "total": len(down_expected)}]
                if d in counted:
                    assert reach[d] == (direct, len(down_expected))
            assert set(reach) == counted
        finally:
            s.close()


# ---------------------------------------------------------------------------
# The trace subcommand
# ---------------------------------------------------------------------------

PROFILE_TOML = """\
key = "alpha"
name = "alpha"
adapter = "fake"
kind = "desk"
domains = ["alpha.test"]

[access]
status = "open"
"""


@pytest.fixture
def run(tmp_path, monkeypatch, capsys, fake_adapter):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "alpha.toml").write_text(PROFILE_TOML, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"
    code = main(["--json", "--runs-dir", str(runs), "init", "demo", "--adapter", "fake", "--topic", "t",
                 "--subject", "S", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha"])
    assert code == ExitCode.OK, capsys.readouterr().out
    capsys.readouterr()
    store = open_store(graph_path(runs / "demo"))
    try:
        build(store, DOCS, EDGES, SOURCE_EDGES, LATER)
    finally:
        store.close()

    def cli(*argv, as_json=True):
        code = main([*(["--json"] if as_json else []), "--runs-dir", str(runs), *argv])
        out = capsys.readouterr().out
        return code, json.loads(out) if as_json else out

    return cli, runs / "demo"


def _graph_bytes(run_dir):
    return graph_path(run_dir).read_bytes()


def test_trace_by_id_url_and_copy_url(run):
    """trace finds a document by id, by its URL in another form and by a copy URL, and reports upstream,
    downstream, reach and a path (Requirements 1.10, 18.1-18.7, 18.10, 18.11)."""
    cli, run_dir = run
    before = _graph_bytes(run_dir)
    code, env = cli("trace", "demo", "--id", "d4", "--to", "wire")
    assert code == ExitCode.OK, env["errors"]
    result = env["result"]
    assert result["document"] == {"id": "d4", "headline": "H d4", "url": "https://alpha.test/d4", "source": "src",
                                  "date": "2025-03-02"}
    assert [r["node"] for r in result["upstream"]] == ["p1", "wire"]
    assert [r["id"] for r in result["downstream"]] == ["d3", "d2", "d1"]
    assert (result["direct_reach"], result["total_reach"]) == (2, 3)
    assert result["path"] == {"nodes": ["d4", "wire"], "kinds": ["link"], "hops": 1}
    for url in ("https://www.alpha.test/d4", "https://beta.test/copy/d4"):
        code, env = cli("trace", "demo", "--url", url)
        assert code == ExitCode.OK, env["errors"]
        assert env["result"]["document"]["id"] == "d4"
        assert "path" not in env["result"]
    code, env = cli("trace", "demo", "--id", "h0", "--to", "h7")
    assert env["result"]["path"] is None
    assert _graph_bytes(run_dir) == before


def test_trace_unknown_and_plain_text(run):
    """An unknown id or URL exits USAGE naming it; plain output has readable sections (Requirements 1.16, 18.10)."""
    cli, run_dir = run
    before = _graph_bytes(run_dir)
    for flag, value in (("--id", "nope"), ("--url", "https://alpha.test/nope")):
        code, env = cli("trace", "demo", flag, value)
        assert code == ExitCode.USAGE
        assert value in env["errors"][0]["message"]
    assert _graph_bytes(run_dir) == before
    code, out = cli("trace", "demo", "--id", "d1", "--to", "h0", as_json=False)
    assert code == ExitCode.OK
    assert "document d1" in out and "upstream: 5 nodes" in out
    assert "depth 3: Source wire" in out and "end point" in out and "via later citation" in out
    assert "reach: direct 0, total 0" in out and "path to h0: no path within 6 hops" in out


def test_trace_locked_graph(run):
    """A graph held by a writer exits LOCKED (Requirement 12.5)."""
    cli, run_dir = run
    holder = open_store(graph_path(run_dir))
    try:
        code, env = cli("trace", "demo", "--id", "d1")
    finally:
        holder.close()
    assert code == ExitCode.LOCKED, env
