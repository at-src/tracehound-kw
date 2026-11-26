"""Property 3: a graph saved to ``.rl``, closed and reopened, and a snapshot of it
taken with ``snapshot_store``, return the same results for every read query.

Validates: Requirements 3.13, 32.1.
"""

# tracehound-v1 Property 3: Save, snapshot and reopen

from __future__ import annotations

import string
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.graph.interface import list_queries, open_store, snapshot_store

EMBEDDING_SIZE = 256

_TEXT = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
    max_size=30,
)
_OPT_TEXT = st.none() | _TEXT
_SLUG = st.text(alphabet=string.ascii_lowercase + string.digits + "_", min_size=1, max_size=12)
_DATE = st.dates().map(lambda d: d.isoformat())
_INT = st.integers(min_value=0, max_value=10_000)
_EMBEDDING = st.none() | st.lists(
    st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, width=32),
    min_size=EMBEDDING_SIZE, max_size=EMBEDDING_SIZE,
)


def _source(key: str):
    return st.fixed_dictionaries({
        "key": st.just(key),
        "name": _TEXT,
        "region": _OPT_TEXT,
        "kind": st.sampled_from(["news service", "newspaper", "broadcaster", "site"]),
        "in_corpus": st.booleans(),
        "access_status": st.none() | st.sampled_from(["open", "partial", "blocked"]),
        "access_note": _OPT_TEXT,
    })


def _url(slug: str) -> str:
    return f"https://example.test/{slug}"


def _document(doc_id: str):
    return st.fixed_dictionaries({
        "id": st.just(doc_id),
        "url": _SLUG.map(_url),
        "canonical_url": st.none() | _SLUG.map(_url),
        "external_ids": st.lists(_SLUG, max_size=3),
        "profile": st.none() | _SLUG,
        "date": st.none() | _DATE,
        "published_at": st.none() | _DATE.map(lambda d: d + "T08:00:00Z"),
        "date_estimated": st.booleans(),
        "headline": _OPT_TEXT,
        "headline_rebuilt": st.booleans(),
        "summary": _OPT_TEXT,
        "authors": st.lists(_TEXT, max_size=3),
        "venue": _OPT_TEXT,
        "type": st.sampled_from(["story", "paper", "page"]),
        "status": st.sampled_from(["ok", "reference", "missing"]),
        "counted": st.booleans(),
        "found_by": st.sampled_from(["listing", "citation", "seed"]),
        "access": st.sampled_from(["direct", "archive"]),
        "text_status": st.none() | st.sampled_from(["full", "partial"]),
        "reason": _OPT_TEXT,
        "generation": st.integers(min_value=1, max_value=5),
        "copies": _INT,
        "copy_sources": st.lists(_SLUG, max_size=3),
        "copy_urls": st.lists(_SLUG.map(_url), max_size=3),
        "earliest_copy_at": st.none() | _DATE,
        "subject_mentions": _INT,
        "word_count": _INT,
        "embedding": _EMBEDDING,
    })


def _run(name: str, generation: int):
    return st.fixed_dictionaries({
        "name": st.just(name),
        "generation": st.just(generation),
        "subject": _TEXT,
        "aliases": st.lists(_TEXT, max_size=3),
        "window_start": _DATE,
        "window_end": _DATE,
        "event_date": st.none() | _DATE,
        "adapter": st.sampled_from(["news", "papers", "fake"]),
        "created_at": _DATE.map(lambda d: d + "T00:00:00Z"),
    })


@st.composite
def graphs(draw):
    """A valid synthetic graph: sources, documents, PUBLISHED links and Run nodes."""
    source_keys = draw(st.lists(_SLUG, unique=True, max_size=5))
    doc_ids = draw(st.lists(st.integers(min_value=0, max_value=10**15), unique=True, max_size=8))
    doc_ids = [f"d-{i:016d}" for i in doc_ids]
    sources = [draw(_source(k)) for k in source_keys]
    documents = [draw(_document(d)) for d in doc_ids]
    published = []
    if source_keys and doc_ids:
        pairs = draw(st.lists(
            st.tuples(st.sampled_from(source_keys), st.sampled_from(doc_ids)),
            unique=True, max_size=12,
        ))
        published = [{"source_key": s, "document_id": d} for s, d in pairs]
    name = draw(_SLUG)
    generations = draw(st.integers(min_value=0, max_value=3))
    runs = [(f"{name}-g{g:04d}", draw(_run(name, g))) for g in range(1, generations + 1)]
    return sources, documents, published, runs


def _params(name: str, documents: list[dict]) -> list[dict | None]:
    """Parameter sets to run read query ``name`` with."""
    info_params = {q.name: q.params for q in list_queries()}[name]
    if not info_params:
        return [None]
    if info_params == ("url",):
        urls = {d["url"] for d in documents}
        urls |= {d["canonical_url"] for d in documents if d["canonical_url"]}
        urls |= {u for d in documents for u in d["copy_urls"]}
        urls.add("https://nowhere.test/")
        return [{"url": u} for u in sorted(urls)]
    raise AssertionError(f"no parameters known for read query {name}: {info_params}")


def _results(store, documents: list[dict]) -> dict:
    out = {}
    for info in list_queries():
        if info.mode != "read":
            continue
        for params in _params(info.name, documents):
            key = (info.name, tuple(sorted((params or {}).items())))
            out[key] = store.read(info.name, params)
    return out


@settings(max_examples=100, deadline=None)
@given(graphs())
def test_save_snapshot_and_reopen_give_same_query_results(graph):
    """Every read query returns the same rows after close and reopen, and from a snapshot (Requirements 3.13, 32.1)."""
    sources, documents, published, runs = graph
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "graph.rl"
        store = open_store(path)
        try:
            store.ensure_schema()
            store.write("upsert_sources", sources)
            store.write("upsert_documents", documents)
            store.write("upsert_published", published)
            for run_id, props in runs:
                store.run("upsert_run", {"id": run_id, "props": props})
            before = _results(store, documents)
        finally:
            store.close()

        reopened = open_store(path, read_only=True)
        try:
            after_reopen = _results(reopened, documents)
        finally:
            reopened.close()
        assert after_reopen == before

        target = Path(tmp) / "snap" / "graph.rl"
        snapshot_store(path, target)
        snap = open_store(target, read_only=True)
        try:
            from_snapshot = _results(snap, documents)
        finally:
            snap.close()
        assert from_snapshot == before
