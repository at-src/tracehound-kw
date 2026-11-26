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
    "06_document_text", "07_claim_text", "08_sentence_embedding", "09_statement_key",
    "10_text_doc", "11_sentence_key", "12_text_fulltext", "13_sentence_fulltext",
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
        "subject_mentions": 2, "word_count": 300,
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
        _doc(2, status="reference", counted=False, profile=None,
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
    """Each Part 1 query file exists with its mode and parameters, and the schema files are 01 to 13 (Requirements 3.10, 3.16)."""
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
    assert {"source_key", "document_id", "claim_key", "run_id", "statement_key", "text_doc_id",
            "sentence_key"} <= set(constraints)
    assert indexes["document_url"] == "RANGE"
    assert indexes["document_text"] == "FULLTEXT"
    assert indexes["claim_text"] == "FULLTEXT"
    assert indexes["text_fulltext"] == "FULLTEXT"
    assert indexes["sentence_fulltext"] == "FULLTEXT"
    assert indexes["sentence_embedding"] == "VECTOR"
    assert "document_embedding" not in indexes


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


# --- merge rules for upserts (Requirement 4.16) ---------------------------------------


def _props(store, key):
    return next(dict(n["properties"]) for n in store.read("graph_nodes") if n["key"] == key)


def test_cited_only_source_row_never_downgrades_a_profile_source(store):
    """A cited-only Source row keeps in_corpus true and sets only unset properties, in either order
    (Requirement 4.16)."""
    profile = SOURCES[0]
    cited = {"key": "examplewire", "name": "examplewire.test", "region": "south", "kind": "site",
             "in_corpus": False, "access_status": None, "access_note": "cited only"}
    store.write("upsert_sources", [profile])
    store.write("upsert_sources", [cited])
    after = _props(store, "examplewire")
    assert after == {"key": "examplewire", "name": "Example Wire", "region": "north", "kind": "news service",
                     "in_corpus": True, "access_status": "open", "access_note": "cited only"}

    store.write("upsert_sources", [cited | {"key": "late"}])
    store.write("upsert_sources", [profile | {"key": "late", "region": None}])
    late = _props(store, "late")
    assert late["in_corpus"] is True and late["name"] == "Example Wire" and late["kind"] == "news service"
    assert late["region"] == "south"   # a null in the profile row leaves the stored region


def test_reference_row_never_overwrites_a_collected_document(store):
    """A reference row merged into a collected document leaves status, counted and type and fills only
    unset properties; a later collected row upgrades a reference document (Requirement 4.16)."""
    reference = _doc(0, status="reference", counted=False, type="paper", profile=None,
                     text_status=None, headline="Cited title", summary=None, venue="Journal of Tests",
                     found_by="citation")
    store.write("upsert_documents", [_doc(0, venue=None)])
    store.write("upsert_documents", [reference])
    props = _props(store, "d-0000000000000000")
    assert (props["status"], props["counted"], props["type"]) == ("ok", True, "story")
    assert props["headline"] == "Harbour plan item 0" and props["found_by"] == "listing"
    assert props["venue"] == "Journal of Tests" and props["text_status"] == "full"
    assert props["profile"] == "examplewire"

    store.write("upsert_documents", [reference | {"id": "d-0000000000000009"}])
    store.write("upsert_documents", [_doc(9, summary=None)])
    upgraded = _props(store, "d-0000000000000009")
    assert (upgraded["status"], upgraded["counted"], upgraded["type"]) == ("ok", True, "story")
    assert upgraded["headline"] == "Harbour plan item 9" and upgraded["venue"] == "Journal of Tests"


def test_null_never_clears_but_a_reread_clears_the_reason(store):
    """A null in a row leaves the stored value, except that a collected row writes status, text_status
    and reason together, so a successful re-read clears the unreadable reason (Requirement 4.16)."""
    store.write("upsert_documents", [_doc(0, status="unreadable", counted=False, text_status=None,
                                          reason="http_404")])
    store.write("upsert_documents", [_doc(0, summary=None, earliest_copy_at=None)])
    props = _props(store, "d-0000000000000000")
    assert props["status"] == "ok" and props["text_status"] == "full" and "reason" not in props
    assert props["summary"] == "Synthetic summary 0."
    assert store.read("document_keys")[0]["id"] == "d-0000000000000000"


# --- full text and subject sentences (Text and Sentence nodes) ---------------------------


def _text_and_sentences(store) -> None:
    store.write("upsert_texts", [{"doc_id": "d-0000000000000000", "text": "Full text of item 0."},
                                 {"doc_id": "d-0000000000000404", "text": "No such document."}])
    store.write("upsert_sentences", [
        {"key": "d-0000000000000000:1", "doc_id": "d-0000000000000000", "index": 1,
         "text": "The Harbour Board said the plan was ready.", "published_at": "2025-03-01T08:00:00Z",
         "embedding": [1.0] + [0.0] * 255},
        {"key": "d-0000000000000001:0", "doc_id": "d-0000000000000001", "index": 0,
         "text": "Harbour Board plan", "published_at": "2025-03-02T08:00:00Z",
         "embedding": [0.0, 1.0] + [0.0] * 254},
    ])
    store.write("set_sentence_groups", [{"key": "d-0000000000000000:1", "group_id": "g-1", "leader": True},
                                        {"key": "d-0000000000000001:0", "group_id": "g-1", "leader": False}])


def test_text_and_sentence_nodes_are_stored_and_left_out_of_the_export(store):
    """Text and Sentence nodes read back with 256-value embeddings, a rerun changes nothing, and the
    export queries leave out Text, Sentence, HAS_TEXT and HAS_SENTENCE (Property 57)."""
    _load(store)
    before = _snapshot(store)
    _text_and_sentences(store)
    assert _snapshot(store) == before
    conn = store._connection()

    def dump():
        return (list(conn.execute("MATCH (d:Document)-[:HAS_TEXT]->(t:Text) RETURN d.id AS id, t.text AS text "
                                  "ORDER BY id")),
                list(conn.execute("MATCH (d:Document)-[:HAS_SENTENCE]->(s:Sentence) RETURN s.key AS key, "
                                  "s.doc_id AS doc, s.index AS i, s.text AS text, s.group_id AS g, "
                                  "s.leader AS leader, size(s.embedding) AS dims ORDER BY key")),
                list(conn.execute("MATCH (n) WHERE n:Text OR n:Sentence RETURN count(n) AS n")))

    first = dump()
    _text_and_sentences(store)
    assert dump() == first
    texts, sentences, count = first
    assert texts == [{"id": "d-0000000000000000", "text": "Full text of item 0."}]
    assert [(s["key"], s["g"], s["leader"], s["dims"]) for s in sentences] == [
        ("d-0000000000000000:1", "g-1", True, 256), ("d-0000000000000001:0", "g-1", False, 256)]
    assert count == [{"n": 3}]
    hits = list(conn.execute(
        "MATCH (s:Sentence {key: 'd-0000000000000000:1'}) "
        "MATCH (m:Sentence) SEARCH m IN (VECTOR INDEX sentence_embedding FOR s.embedding LIMIT 1) SCORE AS score "
        "RETURN m.key AS key, score"))
    assert hits[0]["key"] == "d-0000000000000000:1" and abs(hits[0]["score"] - 1.0) < 1e-6