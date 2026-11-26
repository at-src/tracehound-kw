"""Property 3: a graph saved to ``.rl``, closed and reopened, and a snapshot of it
taken with ``snapshot_store``, return the same results for every read query.

Validates: Requirements 3.13, 32.1.
"""

# tracehound-v1 Property 3: Save, snapshot and reopen

from __future__ import annotations

import re
import string
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.graph.interface import list_queries, open_store, snapshot_store

_TEXT = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
    max_size=30,
)
_OPT_TEXT = st.none() | _TEXT
_SLUG = st.text(alphabet=string.ascii_lowercase + string.digits + "_", min_size=1, max_size=12)
_DATE = st.dates().map(lambda d: d.isoformat())
_INT = st.integers(min_value=0, max_value=10_000)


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
    """A valid synthetic graph: sources, documents, PUBLISHED links, CITES edges and Run nodes."""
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
    cites_doc, cites_source = [], []
    if doc_ids:
        doc_pairs = draw(st.lists(
            st.tuples(st.sampled_from(doc_ids), st.sampled_from(doc_ids)).filter(lambda p: p[0] != p[1]),
            unique=True, max_size=10,
        ))
        cites_doc = [_cites(draw, a, {"to_id": b}) for a, b in doc_pairs]
        if source_keys:
            source_pairs = draw(st.lists(
                st.tuples(st.sampled_from(doc_ids), st.sampled_from(source_keys)), unique=True, max_size=6,
            ))
            cites_source = [_cites(draw, a, {"to_key": k}) for a, k in source_pairs]
    name = draw(_SLUG)
    generations = draw(st.integers(min_value=0, max_value=3))
    runs = [(f"{name}-g{g:04d}", draw(_run(name, g))) for g in range(1, generations + 1)]
    return sources, documents, published, runs, cites_doc, cites_source


def _cites(draw, from_id: str, target: dict) -> dict:
    """One CITES row from ``from_id`` to ``target`` (``to_id`` or ``to_key``)."""
    return {"from_id": from_id, **target,
            "kind": draw(st.sampled_from(["link", "credit", "first_credit", "reference"])),
            "resolution": draw(st.sampled_from(["url", "domain", "host", "name", "external_id"])),
            "evidence": draw(_TEXT), "count": draw(st.integers(min_value=1, max_value=5)),
            "sentence_indexes": draw(st.lists(st.integers(min_value=0, max_value=50), max_size=3)),
            "later": draw(st.booleans())}


LIMIT = 1000
UNKNOWN_ID = "d-unknown"


def _params(name: str, documents: list[dict], source_keys: list[str]) -> list[dict | None]:
    """Parameter sets to run read query ``name`` with; a read query with unknown parameters fails the test."""
    info_params = set({q.name: q.params for q in list_queries()}[name])
    # $limit always takes LIMIT, so a query whose only parameter is $limit needs no entry here.
    extra = {"limit": LIMIT} if "limit" in info_params else {}
    rest = info_params - {"limit"}
    ids = sorted(d["id"] for d in documents) + [UNKNOWN_ID]
    if not rest:
        sets: list[dict] = [{}]
    elif rest == {"url"}:
        urls = {d["url"] for d in documents}
        urls |= {d["canonical_url"] for d in documents if d["canonical_url"]}
        urls |= {u for d in documents for u in d["copy_urls"]}
        urls.add("https://nowhere.test/")
        sets = [{"url": u} for u in sorted(urls)]
    elif rest == {"id"}:
        sets = [{"id": i} for i in ids]
    elif rest == {"ids"}:
        sets = [{"ids": None}, {"ids": ids}, {"ids": ids[:1]}, {"ids": []}]
    elif rest == {"event"}:
        dates = sorted(d["date"] for d in documents if d["date"])
        inside = dates[len(dates) // 2] if dates else "2025-01-01"
        sets = [{"event": inside}, {"event": "0001-01-01"}]
    elif rest == {"from", "to"}:
        targets = ids + sorted(source_keys)
        starts = list(dict.fromkeys(ids[:3] + [UNKNOWN_ID]))
        sets = [{"from": a, "to": b} for a in starts for b in targets]
    elif rest == {"q"}:
        words = sorted({w.lower() for d in documents for w in re.findall(r"\w+", d["headline"] or "")})
        sets = [{"q": w} for w in words[:3]] + [{"q": "nowhere"}]
    elif rest == {"vector"}:
        sets = [{"vector": [1.0] + [0.0] * 255}, {"vector": [0.0] * 255 + [1.0]}]
    elif rest == {"vector", "k"}:
        sets = [{"vector": [1.0] + [0.0] * 255, "k": 5}, {"vector": [0.0] * 255 + [1.0], "k": 1}]
    elif rest == {"vector", "k", "floor"}:
        sets = [{"vector": [1.0] + [0.0] * 255, "k": 5, "floor": 0.0},
                {"vector": [0.0] * 255 + [1.0], "k": 1, "floor": 0.775}]
    elif rest == {"min_n"}:
        sets = [{"min_n": 1}, {"min_n": 2}]
    else:
        raise AssertionError(f"no parameters known for read query {name}: {sorted(info_params)}")
    out = [{**s, **extra} for s in sets]
    return [p or None for p in out]


def _results(store, documents: list[dict], source_keys: list[str]) -> dict:
    out = {}
    for info in list_queries():
        if info.mode != "read":
            continue
        for params in _params(info.name, documents, source_keys):
            key = (info.name, tuple(sorted((k, tuple(v) if isinstance(v, list) else v)
                                           for k, v in (params or {}).items())))
            out[key] = store.read(info.name, params)
    return out


@settings(deadline=None)
@given(graphs())
def test_save_snapshot_and_reopen_give_same_query_results(graph):
    """Every read query returns the same rows after close and reopen, and from a snapshot (Requirements 3.13, 32.1)."""
    sources, documents, published, runs, cites_doc, cites_source = graph
    keys = [s["key"] for s in sources]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "graph.rl"
        store = open_store(path)
        try:
            store.ensure_schema()
            store.write("upsert_sources", sources)
            store.write("upsert_documents", documents)
            store.write("upsert_published", published)
            store.write("upsert_cites_doc", cites_doc)
            store.write("upsert_cites_source", cites_source)
            for run_id, props in runs:
                store.run("upsert_run", {"id": run_id, "props": props})
            before = _results(store, documents, keys)
        finally:
            store.close()

        reopened = open_store(path, read_only=True)
        try:
            after_reopen = _results(reopened, documents, keys)
        finally:
            reopened.close()
        assert after_reopen == before

        target = Path(tmp) / "snap" / "graph.rl"
        snapshot_store(path, target)
        snap = open_store(target, read_only=True)
        try:
            from_snapshot = _results(snap, documents, keys)
        finally:
            snap.close()
        assert from_snapshot == before
