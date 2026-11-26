"""Unit tests for the packaged schema and Part 1 query files (graph/queries/)."""

from __future__ import annotations

import re

import pytest

from tracehound.errors import StoreError
from tracehound.graph import interface
from tracehound.graph.interface import open_store

PART_1_QUERIES = {
    "upsert_run": ("write", ("id", "props")),
    "run_info": ("read", ()),
    "runs_list": ("read", ()),
    "upsert_sources": ("write", ("rows",)),
    "upsert_documents": ("write", ("rows",)),
    "upsert_published": ("write", ("rows",)),
    "document_keys": ("read", ()),
    "document_by_url": ("read", ("url",)),
    "graph_nodes": ("read", ()),
    "graph_relationships": ("read", ()),
}

SCHEMA_FILES = [
    "01_source_key", "02_document_id", "03_claim_key", "04_run_id", "05_document_url",
    "06_document_text", "07_claim_text", "08_document_embedding", "09_statement_key",
]


def _doc(i: int, **over) -> dict:
    row = {
        "id": f"d-{i:016d}", "url": f"https://example.test/a/{i}?utm=x",
        "canonical_url": f"https://example.test/a/{i}", "external_ids": [],
        "profile": "examplewire", "date": f"2025-03-{i + 1:02d}",
        "published_at": f"2025-03-{i + 1:02d}T08:00:00Z", "date_estimated": False,
        "headline": f"Harbour plan item {i}", "headline_rebuilt": False,
        "summary": f"Synthetic summary {i}.", "authors": ["A. Writer"], "venue": None,
        "type": "story", "status": "ok", "counted": True, "found_by": "listing",
        "access": "direct", "text_status": "full", "reason": None, "generation": 1,
        "copies": 0, "copy_sources": [], "copy_urls": [], "earliest_copy_at": None,
        "subject_mentions": 2, "word_count": 300, "embedding": [float(i + 1)] + [0.0] * 255,
    }
    row.update(over)
    return row


SOURCES = [
    {"key": "examplewire", "name": "Example Wire", "region": "north", "kind": "news service",
     "in_corpus": True, "access_status": "open", "access_note": None},
    {"key": "site_example_gov", "name": "example.gov", "region": None, "kind": "site",
     "in_corpus": False, "access_status": None, "access_note": None},
]


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "graph.rl")
    s.ensure_schema()
    yield s
    s.close()


def _load(store) -> None:
    store.write("upsert_sources", SOURCES)
    store.write("upsert_documents", [
        _doc(0, copy_urls=["https://mirror.test/a/0", "https://example.test/a/1"], copies=2),
        _doc(1),
        _doc(2, status="reference", counted=False, profile=None, embedding=None,
             text_status=None, found_by="citation"),
    ])
    store.write("upsert_published", [
        {"source_key": "examplewire", "document_id": "d-0000000000000000"},
        {"source_key": "examplewire", "document_id": "d-0000000000000001"},
        {"source_key": "missing", "document_id": "d-0000000000000001"},
    ])


def _snapshot(store) -> tuple[list, list]:
    return store.read("graph_nodes"), store.read("graph_relationships")


def test_part_1_query_files_have_the_expected_headers():
    """Each Part 1 query file exists with its mode and parameters, and the schema files are 01 to 09 (Requirements 3.10, 3.16)."""
    infos = {i.name: i for i in interface.list_queries()}
    for name, (mode, params) in PART_1_QUERIES.items():
        assert infos[name].mode == mode, name
        assert infos[name].params == params, name
    schema = interface.schema_queries()
    assert [info.name for info, _ in schema] == SCHEMA_FILES
    assert all(info.is_write and info.params == () for info, _ in schema)


def test_part_1_queries_are_bounded_and_ordered():
    """Read queries that can return many rows have ORDER BY; no unbounded variable-length path (Requirement 3.14)."""
    for name in PART_1_QUERIES:
        text = interface.load_query(name)
        body = "\n".join(line for line in text.splitlines() if not line.strip().startswith("//"))
        if interface.default_loader().info(name).mode == "read":
            assert "ORDER BY" in body, name
        assert not re.search(r"\]->?\s*[*+]|-\[[^\]]*\*", body), name


def test_ensure_schema_twice_keeps_constraints_and_indexes(tmp_path):
    """ensure_schema creates the constraints and indexes and is safe to apply again (Requirement 3.10)."""
    s = open_store(tmp_path / "graph.rl")
    try:
        s.ensure_schema()
        s.ensure_schema()
        s.write("upsert_documents", [_doc(0)])
        with pytest.raises(StoreError):
            s._committed("CREATE (:Document {id: 'd-0000000000000000'})", None, "probe")
        conn = s._connection()
        constraints = sorted(r["name"] for r in conn.execute("SHOW CONSTRAINTS"))
        indexes = {r["name"]: r["type"] for r in conn.execute("SHOW INDEXES")}
    finally:
        s.close()
    assert {"source_key", "document_id", "claim_key", "run_id", "statement_key"} <= set(constraints)
    assert indexes["document_url"] == "RANGE"
    assert indexes["document_text"] == "FULLTEXT"
    assert indexes["claim_text"] == "FULLTEXT"
    assert indexes["document_embedding"] == "VECTOR"


def test_upserts_read_back_and_are_idempotent(store):
    """Sources, documents and PUBLISHED read back, and a second load changes nothing (Requirements 4.1, 4.2, 4.11)."""
    _load(store)
    first = _snapshot(store)
    _load(store)
    assert _snapshot(store) == first

    nodes, rels = first
    assert [(n["label"], n["key"]) for n in nodes] == [
        ("Document", "d-0000000000000000"), ("Document", "d-0000000000000001"),
        ("Document", "d-0000000000000002"), ("Source", "examplewire"), ("Source", "site_example_gov"),
    ]
    doc0 = dict(nodes[0]["properties"])
    assert doc0["access"] == "direct" and doc0["generation"] == 1 and "embedding" not in doc0
    assert [k for k, _ in nodes[0]["properties"]] == sorted(doc0)
    assert [(r["type"], r["from_key"], r["to_key"]) for r in rels] == [
        ("PUBLISHED", "examplewire", "d-0000000000000000"),
        ("PUBLISHED", "examplewire", "d-0000000000000001"),
    ]
    assert all(r["from_label"] == "Source" and r["to_label"] == "Document" for r in rels)


def test_upsert_documents_keeps_first_generation(store):
    """A document rewritten in a later generation keeps the generation that added it (Requirement 4.11)."""
    store.write("upsert_documents", [_doc(0, status="reference", counted=False)])
    store.write("upsert_documents", [_doc(0, generation=2)])
    props = dict(store.read("graph_nodes")[0]["properties"])
    assert props["generation"] == 1 and props["status"] == "ok"


def test_document_keys_and_document_by_url(store):
    """document_keys lists every document in id order; document_by_url finds canonical then copy matches."""
    _load(store)
    keys = store.read("document_keys")
    assert [k["id"] for k in keys] == ["d-0000000000000000", "d-0000000000000001", "d-0000000000000002"]
    assert keys[0]["copy_urls"] == ["https://mirror.test/a/0", "https://example.test/a/1"]
    assert keys[2]["status"] == "reference"

    assert store.read("document_by_url", {"url": "https://mirror.test/a/0"}) == [
        {"id": "d-0000000000000000", "matched_by": "copy"}]
    assert store.read("document_by_url", {"url": "https://example.test/a/1"}) == [
        {"id": "d-0000000000000001", "matched_by": "canonical"},
        {"id": "d-0000000000000000", "matched_by": "copy"},
    ]
    assert store.read("document_by_url", {"url": "https://nowhere.test/"}) == []


def test_run_nodes_per_generation(store):
    """One Run node per generation; run_info gives the latest, runs_list orders by generation, earlier runs stay (Requirement 4.7)."""
    assert store.read("run_info") == []
    base = {"name": "demo", "subject": "Harbour Board", "aliases": ["the board"],
            "window_start": "2025-03-01", "window_end": "2025-03-31", "event_date": None,
            "adapter": "fake", "created_at": "2025-04-01T00:00:00Z"}
    store.run("upsert_run", {"id": "demo-g0002", "props": base | {"generation": 2,
                                                               "created_at": "2025-04-02T00:00:00Z"}})
    assert store.run("upsert_run", {"id": "demo-g0001", "props": base | {"generation": 1}}) == [
        {"id": "demo-g0001", "generation": 1}]
    store.run("upsert_run", {"id": "demo-g0002", "props": {"new_documents": 3,
                                                           "analyses_ran": ["citations"]}})

    latest = store.read("run_info")
    assert len(latest) == 1
    assert latest[0]["id"] == "demo-g0002" and latest[0]["new_documents"] == 3
    assert latest[0]["analyses_ran"] == ["citations"] and latest[0]["event_date"] is None
    assert latest[0]["subject"] == "Harbour Board"

    runs = store.read("runs_list")
    assert [r["generation"] for r in runs] == [1, 2]
    assert runs[0]["new_documents"] is None and runs[0]["created_at"] == "2025-04-01T00:00:00Z"
    assert set(runs[0]) == set(latest[0])


def test_graph_relationships_include_cites_properties(store):
    """graph_relationships returns relationship properties and orders parallel edges by kind (Requirement 4.2)."""
    _load(store)
    conn = store._connection()
    conn.execute(
        "MATCH (a:Document {id: 'd-0000000000000001'}), (b:Document {id: 'd-0000000000000000'}) "
        "CREATE (a)-[:CITES {kind: 'link', resolution: 'url', count: 1}]->(b), "
        "(a)-[:CITES {kind: 'credit', resolution: 'claim_date', count: 2}]->(b)")
    cites = [r for r in store.read("graph_relationships") if r["type"] == "CITES"]
    assert [r["properties"]["kind"] for r in cites] == ["credit", "link"]
    assert cites[1]["properties"] == {"kind": "link", "resolution": "url", "count": 1}
