"""Property 54: no order or batch split of upsert rows downgrades a Source or Document node.

Rows for the same keys arrive from more than one stage: a profile source is
written by collect and again as a cited-only source, and a paper is written as
a reference document before or after it is collected. The rows are written in
any order and any batch split, and the graph is checked after every write.

Validates: Requirements 4.16, 3.7.
"""

# tracehound-v1 Property 54: Upserts never downgrade a node

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.graph.interface import open_store

SOURCE_KEYS = ("examplewire", "site_example_test")
DOC_IDS = ("d-0000000000000001", "d-0000000000000002")
SOURCE_PROPS = ("name", "region", "kind", "access_status", "access_note")
DOC_PROPS = ("url", "canonical_url", "external_ids", "profile", "date", "published_at", "date_estimated",
             "headline", "headline_rebuilt", "summary", "authors", "venue", "found_by", "access",
             "generation", "copies", "copy_sources", "copy_urls", "earliest_copy_at", "subject_mentions",
             "word_count")
COLLECTED = ("ok", "unreadable")


def _maybe(values) -> st.SearchStrategy:
    return st.none() | st.sampled_from(values)


@st.composite
def _source_row(draw) -> dict:
    return {
        "key": draw(st.sampled_from(SOURCE_KEYS)),
        "in_corpus": draw(st.booleans()),
        "name": draw(_maybe(["Example Wire", "examplewire.test", "Wire"])),
        "region": draw(_maybe(["north", "south"])),
        "kind": draw(_maybe(["news service", "site"])),
        "access_status": draw(_maybe(["open", "partial"])),
        "access_note": draw(_maybe(["note a", "note b"])),
    }


@st.composite
def _document_row(draw) -> dict:
    status = draw(st.sampled_from(["ok", "unreadable", "reference"]))
    if status == "ok":
        counted, text_status, reason = draw(st.booleans()), draw(st.sampled_from(["full", "partial"])), None
    elif status == "unreadable":
        counted, text_status, reason = False, None, draw(st.sampled_from(["http_404", "timeout"]))
    else:
        # A reference document is metadata only: it has no read outcome.
        counted, text_status, reason = False, None, None
    embedding = draw(st.none() | st.integers(1, 3).map(lambda i: [float(i)] + [0.0] * 255))
    return {
        "id": draw(st.sampled_from(DOC_IDS)), "status": status, "counted": counted,
        "type": draw(st.sampled_from(["story", "paper", "primary"])),
        "text_status": text_status, "reason": reason,
        "url": draw(_maybe(["https://example.test/a/1", "https://example.test/a/1?x=2"])),
        "canonical_url": draw(_maybe(["https://example.test/a/1"])),
        "external_ids": draw(_maybe([["doi:10.1234/x"], ["doi:10.1234/x", "openalex:W1"]])),
        "profile": draw(_maybe(["examplewire"])),
        "date": draw(_maybe(["2025-03-04", "2025-03-05"])),
        "published_at": draw(_maybe(["2025-03-04T09:30:00Z"])),
        "date_estimated": draw(st.none() | st.booleans()),
        "headline": draw(_maybe(["Harbour plan", "Cited title"])),
        "headline_rebuilt": draw(st.none() | st.booleans()),
        "summary": draw(_maybe(["Synthetic summary."])),
        "authors": draw(_maybe([["A. Writer"], ["A. Writer", "B. Writer"]])),
        "venue": draw(_maybe(["Journal of Tests"])),
        "found_by": draw(_maybe(["listing", "citation", "seed"])),
        "access": draw(_maybe(["direct", "archived"])),
        "generation": draw(st.integers(1, 3)),
        "copies": draw(st.none() | st.integers(0, 3)),
        "copy_sources": draw(_maybe([["wire"], []])),
        "copy_urls": draw(_maybe([["https://mirror.test/a/1"]])),
        "earliest_copy_at": draw(_maybe(["2025-03-04T06:00:00Z"])),
        "subject_mentions": draw(st.none() | st.integers(0, 5)),
        "word_count": draw(st.none() | st.integers(0, 900)),
        "embedding": embedding,
    }


@st.composite
def _sequence(draw) -> dict:
    ops = draw(st.lists(st.one_of(_source_row().map(lambda r: ("upsert_sources", r)),
                                  _document_row().map(lambda r: ("upsert_documents", r))),
                        min_size=1, max_size=12))
    # Split the sequence into consecutive writes, each with its own batch size.
    chunks, i = [], 0
    while i < len(ops):
        size = draw(st.integers(1, len(ops) - i))
        chunks.append((ops[i:i + size], draw(st.integers(1, 4))))
        i += size
    return {"ops": ops, "chunks": chunks}


def _write(store, chunks) -> list:
    """Write every chunk in order and return the graph state after each chunk."""
    states = []
    for ops, batch_size in chunks:
        # A query's rows keep their order; Source and Document keys never meet, so writing a
        # chunk's sources before its documents keeps the order of the rows for every key.
        for query in ("upsert_sources", "upsert_documents"):
            rows = [row for name, row in ops if name == query]
            if rows:
                store.write(query, rows, batch_size=batch_size)
        states.append(_state(store))
    return states


def _state(store) -> dict:
    """Every node's properties by (label, key), with whether a document holds an embedding."""
    out = {(n["label"], n["key"]): dict(n["properties"]) for n in store.read("graph_nodes")}
    conn = store._connection()  # noqa: SLF001  (the embedding is left out of graph_nodes)
    for row in conn.execute("MATCH (d:Document) RETURN d.id AS id, d.embedding IS NOT NULL AS has"):
        if row["has"]:
            out[("Document", row["id"])]["embedding"] = True
    return out


def _check_no_value_lost(before: dict, after: dict, ops) -> None:
    collected = {row["id"] for name, row in ops if name == "upsert_documents" and row["status"] in COLLECTED}
    for node, props in before.items():
        label, key = node
        for prop, value in props.items():
            if value is None or after[node].get(prop) is not None:
                continue
            # Only a collected-document row may clear text_status or reason (the read outcome).
            assert label == "Document" and prop in ("text_status", "reason") and key in collected, (node, prop)


@settings(max_examples=100, deadline=None)
@given(seq=_sequence())
def test_upserts_never_downgrade_a_node(seq):
    """For any order and batch split of Source and Document rows: in_corpus is true when any row had it
    true, a Source property set by an in_corpus row changes only through another in_corpus row, a
    collected document keeps the status, counted and type of its last collected row, no stored value
    becomes null except the read outcome of a collected row, and writing it all again changes nothing
    (Requirements 4.16, 3.7)."""
    with tempfile.TemporaryDirectory() as tmp:
        store = open_store(Path(tmp) / "graph.rl")
        try:
            store.ensure_schema()
            states = _write(store, seq["chunks"])
            again = _write(store, seq["chunks"])
        finally:
            store.close()

    before = {}
    for (ops, _), after in zip(seq["chunks"], states, strict=True):
        _check_no_value_lost(before, after, ops)
        before = after
    final = states[-1]

    sources = [row for name, row in seq["ops"] if name == "upsert_sources"]
    for key in {row["key"] for row in sources}:
        rows = [row for row in sources if row["key"] == key]
        props = final[("Source", key)]
        assert props["in_corpus"] is any(row["in_corpus"] for row in rows)
        for prop in SOURCE_PROPS:
            setters = [row[prop] for row in rows if row["in_corpus"] and row[prop] is not None]
            if setters:
                assert props[prop] == setters[-1], prop

    documents = [row for name, row in seq["ops"] if name == "upsert_documents"]
    for doc_id in {row["id"] for row in documents}:
        props = final[("Document", doc_id)]
        rows = [row for row in documents if row["id"] == doc_id]
        collected = [row for row in rows if row["status"] in COLLECTED]
        if collected:
            last = collected[-1]
            assert (props["status"], props["counted"], props["type"]) == (
                last["status"], last["counted"], last["type"])
        assert props["generation"] == rows[0]["generation"]
        for prop in DOC_PROPS:
            if any(row[prop] is not None for row in rows):
                assert props.get(prop) is not None, prop

    assert again[-1] == final
