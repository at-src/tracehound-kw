"""Unit tests for the graph store through the package's own query files (graph/interface.py,
graph/relate_store.py).

The fixture-query tests in test_relate_store.py and test_graph_interface.py cover the loader
and the backend in isolation; these go through ``open_store`` with the packaged queries and
also check that refused calls send nothing to the graph.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tracehound.errors import ExitCode, StoreError, StoreLocked, exit_code_for
from tracehound.graph.interface import QueryLoader, open_store, snapshot_store
from tracehound.graph.relate_store import RelateStore

BAD = Path(__file__).resolve().parents[1] / "fixtures" / "queries_bad"


def _source(i: int, **over) -> dict:
    row = {"key": f"src{i:03d}", "name": f"Source {i}", "region": None, "kind": "news service",
           "in_corpus": True, "access_status": "open", "access_note": None}
    row.update(over)
    return row


class _Counting:
    """Wraps a Relate connection and counts the statements sent through it."""

    def __init__(self, conn) -> None:
        object.__setattr__(self, "_real", conn)
        object.__setattr__(self, "sent", 0)

    def __getattr__(self, name):
        return getattr(self._real, name)

    def __setattr__(self, name, value):
        setattr(self._real, name, value)

    def execute(self, text, params=None):
        object.__setattr__(self, "sent", self.sent + 1)
        return self._real.execute(text, params)


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "graph.rl")
    s.ensure_schema()
    yield s
    s.close()


@pytest.fixture
def counted(store, monkeypatch):
    spy = _Counting(store._conn)
    monkeypatch.setattr(store, "_conn", spy)
    return store, spy


def _catalogue(store) -> tuple[list, list]:
    conn = store._connection()
    constraints = sorted((dict(r) for r in conn.execute("SHOW CONSTRAINTS")), key=lambda r: r["name"])
    indexes = sorted((dict(r) for r in conn.execute("SHOW INDEXES")), key=lambda r: r["name"])
    return constraints, indexes


@pytest.mark.parametrize("call", [
    lambda s: s.read("no_such_query"),
    lambda s: s.run("no_such_query", {}),
    lambda s: s.write("no_such_query", [{"key": "x"}]),
])
def test_unknown_query_name_raises_key_error_and_sends_nothing(counted, call):
    """read, run and write with an unknown name raise KeyError naming it, with nothing sent to the
    graph (Requirement 3.4)."""
    store, spy = counted
    with pytest.raises(KeyError) as caught:
        call(store)
    assert caught.value.args == ("no_such_query",)
    assert spy.sent == 0


@pytest.mark.parametrize(("call", "named"), [
    (lambda s: s.read("document_by_url"), "missing $url"),
    (lambda s: s.read("document_by_url", {"url": "u", "limit": 1}), "extra $limit"),
    (lambda s: s.read("run_info", {"id": "x"}), "extra $id"),
    (lambda s: s.run("upsert_run", {"id": "demo-g0001"}), "missing $props"),
    (lambda s: s.write("upsert_run", [{"id": "x"}]), "missing $id, $props; extra $rows"),
])
def test_parameter_mismatch_is_refused_before_sending(counted, call, named):
    """A packaged query called with the wrong parameter set raises a StoreError naming the
    parameters, with nothing sent to the graph (Requirement 3.3)."""
    store, spy = counted
    with pytest.raises(StoreError) as caught:
        call(store)
    assert named in caught.value.message
    assert caught.value.code == "store.query_params"
    assert spy.sent == 0


@pytest.mark.parametrize(("name", "params"), [
    ("upsert_run", {"id": "demo-g0001", "props": {"generation": 1}}),
    ("upsert_sources", {"rows": [_source(0)]}),
])
def test_write_query_on_read_is_refused_and_graph_unchanged(counted, name, params):
    """A write-mode packaged query passed to read raises a StoreError naming it, sends nothing and
    leaves the graph unchanged (Requirement 3.17)."""
    store, spy = counted
    before = store.read("graph_nodes")
    sent = spy.sent
    with pytest.raises(StoreError) as caught:
        store.read(name, params)
    assert name in caught.value.message
    assert caught.value.code == "store.query_mode"
    assert spy.sent == sent
    assert store.read("graph_nodes") == before == []


def test_bad_header_is_refused_before_sending(tmp_path, monkeypatch):
    """A query file with a missing header line raises an error naming the file, with nothing sent
    (Requirement 3.16)."""
    s = RelateStore(tmp_path / "graph.rl", loader=QueryLoader(BAD))
    spy = _Counting(s._conn)
    monkeypatch.setattr(s, "_conn", spy)
    try:
        for call in (lambda: s.read("no_mode"), lambda: s.run("no_params", {}),
                     lambda: s.write("no_returns", [])):
            with pytest.raises(StoreError) as caught:
                call()
            assert caught.value.code == "store.query_header"
        assert spy.sent == 0
    finally:
        monkeypatch.undo()
        s.close()


def test_failed_batch_of_package_query_rolls_back_only_that_batch(store):
    """With upsert_sources in batches of 2, a batch holding a null key leaves none of its rows,
    earlier batches stay, and the error carries Relate's status (Requirement 3.9)."""
    rows = [_source(i) for i in range(5)] + [_source(5, key=None)] + [_source(6)]
    with pytest.raises(StoreError) as caught:
        store.write("upsert_sources", rows, batch_size=2)
    assert caught.value.status is not None
    keys = [n["key"] for n in store.read("graph_nodes")]
    assert keys == ["src000", "src001", "src002", "src003"]


def test_open_of_held_store_raises_lock_mapping_to_locked(tmp_path):
    """open_store on a graph held by another connection raises StoreLocked, which maps to LOCKED,
    and the graph is unchanged afterwards (Requirement 3.11)."""
    path = tmp_path / "graph.rl"
    holder = open_store(path)
    try:
        holder.ensure_schema()
        holder.write("upsert_sources", [_source(0)])
        before = holder.read("graph_nodes")
        for read_only in (False, True):
            with pytest.raises(StoreLocked) as caught:
                open_store(path, read_only=read_only)
            assert exit_code_for(caught.value) is ExitCode.LOCKED
    finally:
        holder.close()
    reopened = open_store(path, read_only=True)
    try:
        assert reopened.read("graph_nodes") == before
    finally:
        reopened.close()


def test_snapshot_store_gives_a_store_that_reopens(tmp_path):
    """A snapshot of a closed store reopens read-only with the same rows, reopens writable with its
    schema intact, and is independent of the original (Requirement 3.13)."""
    path = tmp_path / "graph.rl"
    s = open_store(path)
    s.ensure_schema()
    s.write("upsert_sources", [_source(i) for i in range(3)])
    s.run("upsert_run", {"id": "demo-g0001", "props": {"generation": 1, "name": "demo"}})
    before = {q: s.read(q) for q in ("graph_nodes", "graph_relationships", "run_info", "runs_list")}
    catalogue = _catalogue(s)
    s.close()

    target = tmp_path / "snapshots" / "g0001.rl"
    snapshot_store(path, target)
    assert target.is_file() and not target.with_name(target.name + ".partial").exists()

    snap = open_store(target, read_only=True)
    try:
        assert {q: snap.read(q) for q in before} == before
    finally:
        snap.close()

    snap = open_store(target)
    try:
        assert _catalogue(snap) == catalogue
        snap.write("upsert_sources", [_source(9)])
        with pytest.raises(StoreError):
            snap._committed("CREATE (:Source {key: 'src000'})", None, "probe")
    finally:
        snap.close()

    original = open_store(path, read_only=True)
    try:
        assert original.read("graph_nodes") == before["graph_nodes"]
    finally:
        original.close()


def test_ensure_schema_twice_leaves_constraints_and_indexes_unchanged(store):
    """A second ensure_schema completes and leaves the set of constraints and indexes exactly as the
    first left it (Requirement 3.10)."""
    first = _catalogue(store)
    store.ensure_schema()
    assert _catalogue(store) == first
    assert first[0] and first[1]
