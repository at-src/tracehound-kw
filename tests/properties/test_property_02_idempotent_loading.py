"""Property 2: writing the same rows twice with the same write query leaves the graph as after the first write.

Validates: Requirements 3.7.
"""

# tracehound-v1 Property 2: Idempotent loading

from __future__ import annotations

import string
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.graph.interface import open_store

_TEXT = st.text(alphabet=string.ascii_letters + string.digits + " .,-", max_size=30)
_OPT_TEXT = st.none() | _TEXT
_KEY = st.text(alphabet=string.ascii_lowercase + string.digits + "_", min_size=1, max_size=12)
_DATE = st.dates().map(lambda d: d.isoformat())
_URL = st.integers(0, 10_000).map(lambda i: f"https://example.test/a/{i}")


@st.composite
def _source(draw, key: str) -> dict:
    return {
        "key": key, "name": draw(_TEXT), "region": draw(_OPT_TEXT),
        "kind": draw(st.sampled_from(["news service", "site", "outlet"])),
        "in_corpus": draw(st.booleans()),
        "access_status": draw(st.none() | st.sampled_from(["open", "partial", "blocked"])),
        "access_note": draw(_OPT_TEXT),
    }


@st.composite
def _document(draw, doc_id: str, profiles: list[str]) -> dict:
    date = draw(_DATE)
    return {
        "id": doc_id, "url": draw(_URL), "canonical_url": draw(_URL),
        "external_ids": draw(st.lists(_KEY, max_size=2)),
        "profile": draw(st.none() | st.sampled_from(profiles)) if profiles else None,
        "date": date, "published_at": draw(st.none() | st.just(f"{date}T08:00:00Z")),
        "date_estimated": draw(st.booleans()),
        "headline": draw(_TEXT), "headline_rebuilt": draw(st.booleans()),
        "summary": draw(_OPT_TEXT), "authors": draw(st.lists(_TEXT, max_size=3)),
        "venue": draw(_OPT_TEXT),
        "type": draw(st.sampled_from(["story", "paper", "page"])),
        "status": draw(st.sampled_from(["ok", "reference", "missing"])),
        "counted": draw(st.booleans()),
        "found_by": draw(st.sampled_from(["listing", "citation", "seed"])),
        "access": draw(st.sampled_from(["direct", "archived"])),
        "text_status": draw(st.none() | st.sampled_from(["full", "partial"])),
        "reason": draw(_OPT_TEXT), "generation": draw(st.integers(1, 5)),
        "copies": draw(st.integers(0, 5)), "copy_sources": draw(st.lists(_KEY, max_size=3)),
        "copy_urls": draw(st.lists(_URL, max_size=3)),
        "earliest_copy_at": draw(st.none() | st.just(f"{date}T06:00:00Z")),
        "subject_mentions": draw(st.integers(0, 50)), "word_count": draw(st.integers(0, 5000)),
    }


@st.composite
def _batch(draw) -> dict:
    source_keys = draw(st.lists(_KEY, min_size=1, max_size=5, unique=True))
    sources = [draw(_source(k)) for k in source_keys]
    doc_ids = [f"d-{i:016x}" for i in draw(
        st.lists(st.integers(0, 2**63), max_size=8, unique=True))]
    documents = [draw(_document(i, source_keys)) for i in doc_ids]
    pairs = [{"source_key": s, "document_id": d} for s in source_keys for d in doc_ids]
    published = draw(st.lists(st.sampled_from(pairs), max_size=10, unique_by=lambda p: (
        p["source_key"], p["document_id"]))) if pairs else []
    texts = [{"doc_id": d, "text": draw(_TEXT)} for d in doc_ids if draw(st.booleans())]
    sentences = [
        {"key": f"{d}:{i}", "doc_id": d, "index": i, "text": draw(_TEXT),
         "published_at": draw(st.none() | st.just("2025-03-01T08:00:00Z")),
         "embedding": draw(st.lists(st.floats(-1.0, 1.0, allow_nan=False, width=32), min_size=256, max_size=256))}
        for d in doc_ids for i in range(draw(st.integers(0, 2)))]
    run_props = {
        "name": draw(_KEY), "subject": draw(_TEXT), "aliases": draw(st.lists(_TEXT, max_size=3)),
        "window_start": draw(_DATE), "window_end": draw(_DATE), "adapter": "fake",
        "generation": draw(st.integers(1, 5)), "created_at": "2025-04-01T00:00:00Z",
    }
    return {
        "sources": sources, "documents": documents, "published": published,
        "texts": texts, "sentences": sentences,
        "run_props": run_props, "batch_size": draw(st.integers(1, 500)),
    }


def _load(store, batch: dict) -> None:
    size = batch["batch_size"]
    store.write("upsert_sources", batch["sources"], batch_size=size)
    store.write("upsert_documents", batch["documents"], batch_size=size)
    store.write("upsert_published", batch["published"], batch_size=size)
    store.write("upsert_texts", batch["texts"], batch_size=size)
    store.write("upsert_sentences", batch["sentences"], batch_size=size)
    store.run("upsert_run", {"id": f"{batch['run_props']['name']}-g0001",
                             "props": batch["run_props"]})


def _snapshot(store) -> tuple[list, list, list]:
    # Text and Sentence are left out of graph_nodes; they are read through text_of and sentences_of.
    ids = sorted(n["key"] for n in store.read("graph_nodes") if n["label"] == "Document")
    stored = [("text", r) for i in ids for r in store.read("text_of", {"id": i})]
    stored += [("sentence", r) for i in ids for r in store.read("sentences_of", {"id": i})]
    counts = {r["label"]: r["count"] for r in store.read("node_counts")}
    nodes = [{"n": counts.get("Text", 0) + counts.get("Sentence", 0)}]
    return store.read("graph_nodes"), store.read("graph_relationships"), stored + nodes


@settings(deadline=None)
@given(batch=_batch())
def test_loading_the_same_rows_twice_leaves_the_graph_unchanged(batch):
    """Writing the same sources, documents, PUBLISHED rows, Text and Sentence rows and Run twice gives
    the same nodes, relationships and property values as writing them once (Requirement 3.7)."""
    with tempfile.TemporaryDirectory() as tmp:
        store = open_store(Path(tmp) / "graph.rl")
        try:
            store.ensure_schema()
            _load(store, batch)
            first = _snapshot(store)
            _load(store, batch)
            second = _snapshot(store)
        finally:
            store.close()
    nodes, rels, stored = first
    assert len(nodes) == len(batch["sources"]) + len(batch["documents"]) + 1
    assert len(rels) == len(batch["published"])
    assert stored[-1] == {"n": len(batch["texts"]) + len(batch["sentences"])}
    assert second == first
