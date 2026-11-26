"""Unit tests for the Relate graph store (graph/relate_store.py)."""

from __future__ import annotations

from pathlib import Path

import pytest
import relate

from tracehound.errors import ExitCode, StoreError, StoreLocked, exit_code_for
from tracehound.graph.interface import GraphStore, QueryLoader, WriteStats, open_store, snapshot_store
from tracehound.graph.relate_store import RelateStore, relate_snapshot

QUERIES = Path(__file__).resolve().parents[2] / "fixtures" / "queries"


@pytest.fixture
def loader() -> QueryLoader:
    return QueryLoader(QUERIES)


@pytest.fixture
def store(tmp_path, loader):
    s = RelateStore(tmp_path / "graph.rl", loader=loader)
    s.ensure_schema()
    yield s
    s.close()


def _items(n: int, start: int = 0) -> list[dict]:
    return [{"key": f"k{i:04d}", "label": f"item {i}"} for i in range(start, start + n)]


def _count(store) -> int:
    return store.read("item_count")[0]["n"]


def test_open_store_returns_a_relate_store(tmp_path):
    """open_store dispatches to RelateStore, which satisfies GraphStore (Requirement 3.15)."""
    s = open_store(tmp_path / "graph.rl")
    try:
        assert isinstance(s, RelateStore)
        assert isinstance(s, GraphStore)
        assert (tmp_path / "graph.rl").is_file()
    finally:
        s.close()


def test_write_read_round_trip_returns_plain_dicts(store):
    """Rows written come back as plain dicts from a consumed cursor (Requirements 3.6, 3.7)."""
    stats = store.write("upsert_items", _items(3))
    assert stats == WriteStats(nodes_created=3, relationships_created=0, properties_set=6)
    rows = store.read("items_by_limit", {"limit": 10})
    assert rows == [{"key": "k0000"}, {"key": "k0001"}, {"key": "k0002"}]
    assert all(type(r) is dict for r in rows)
    assert store.run("rename_item", {"key": "k0001", "label": "renamed"}) == [{"key": "k0001"}]


def test_writing_the_same_rows_twice_changes_nothing(store):
    """A second write of the same rows creates no nodes (Requirement 3.7)."""
    store.write("upsert_items", _items(5))
    second = store.write("upsert_items", _items(5))
    assert second.nodes_created == 0
    assert _count(store) == 5


def test_rows_over_the_batch_size_are_split(tmp_path, loader, monkeypatch):
    """1,201 rows go out as batches of 500, 500 and 201 (Requirement 3.8)."""
    s = RelateStore(tmp_path / "graph.rl", loader=loader)
    sizes: list[int] = []
    real_committed = s._committed

    def spy(text, params, action):
        sizes.append(len(params["rows"]))
        return real_committed(text, params, action)

    monkeypatch.setattr(s, "_committed", spy)
    try:
        stats = s.write("upsert_items", _items(1201))
        assert sizes == [500, 500, 201]
        assert stats.nodes_created == 1201
        assert _count(s) == 1201
    finally:
        s.close()


def test_failed_batch_is_rolled_back_and_earlier_batches_stay(store):
    """A batch that breaks the uniqueness constraint leaves none of its rows; earlier batches stay
    (Requirement 3.9)."""
    # Batches of 2: (k0000, k0001), (k0002, k0003), then (k0004, null key). MERGE on a
    # null key fails, so the third batch fails and k0004 must not remain.
    rows = _items(5) + [{"key": None, "label": "bad"}]
    with pytest.raises(StoreError) as caught:
        store.write("upsert_items", rows, batch_size=2)
    assert caught.value.status is not None
    assert [r["key"] for r in store.read("items_by_limit", {"limit": 10})] == [
        "k0000", "k0001", "k0002", "k0003"]


def test_failed_batch_inside_one_batch_leaves_no_partial_rows(store):
    """When the failing row is in the same batch as good rows, none of them remain (Requirement 3.9)."""
    rows = _items(3) + [{"key": None, "label": "bad"}]
    with pytest.raises(StoreError):
        store.write("upsert_items", rows)
    assert _count(store) == 0


def test_retryable_conflict_is_retried_once(store, monkeypatch):
    """A retryable Relate error retries the batch once; a second one is raised (Requirement 3.12)."""
    real = store._conn
    failures = {"left": 1}

    class Flaky:
        def __getattr__(self, name):
            return getattr(real, name)

        def __setattr__(self, name, value):
            setattr(real, name, value)

        def execute(self, text, params=None):
            if failures["left"]:
                failures["left"] -= 1
                exc = relate.DatabaseError("write conflict")
                exc.retryable = True
                exc.gql_status = "40001"
                raise exc
            return real.execute(text, params)

    monkeypatch.setattr(store, "_conn", Flaky())
    store.write("upsert_items", _items(2))
    assert _count(store) == 2

    failures["left"] = 2
    with pytest.raises(StoreError) as caught:
        store.write("upsert_items", _items(2, start=2))
    assert caught.value.status == "40001"
    monkeypatch.setattr(store, "_conn", real)
    assert _count(store) == 2


def test_transaction_rolls_back_every_write_on_error(store):
    """Writes grouped in transaction() are all undone when the block raises."""
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.write("upsert_items", _items(3))
            raise RuntimeError("stop")
    assert _count(store) == 0
    with store.transaction():
        store.write("upsert_items", _items(3))
    assert _count(store) == 3


def test_second_open_raises_store_locked(tmp_path, loader):
    """A held store raises StoreLocked, which maps to LOCKED (Requirements 3.11, 1.17)."""
    path = tmp_path / "graph.rl"
    first = RelateStore(path, loader=loader)
    try:
        for read_only in (False, True):
            with pytest.raises(StoreLocked) as caught:
                RelateStore(path, read_only=read_only, loader=loader)
            assert exit_code_for(caught.value) is ExitCode.LOCKED
    finally:
        first.close()
    RelateStore(path, loader=loader).close()


def test_read_only_open_of_missing_store_is_a_store_error(tmp_path, loader):
    """A missing store is a StoreError, not a lock, and creates no file."""
    path = tmp_path / "missing.rl"
    with pytest.raises(StoreError) as caught:
        RelateStore(path, read_only=True, loader=loader)
    assert not isinstance(caught.value, StoreLocked)
    assert not path.exists()


def test_write_on_read_only_store_is_a_store_error(tmp_path, loader):
    path = tmp_path / "graph.rl"
    RelateStore(path, loader=loader).close()
    ro = RelateStore(path, read_only=True, loader=loader)
    try:
        with pytest.raises(StoreError) as caught:
            ro.write("upsert_items", _items(1))
        assert caught.value.status == "42N18"
    finally:
        ro.close()


def test_ensure_schema_twice_is_safe(store):
    """Schema files apply in order and a rerun succeeds (Requirement 3.10)."""
    store.ensure_schema()
    store.write("upsert_items", _items(1))
    assert _count(store) == 1


def test_reopen_and_snapshot_return_the_same_rows(tmp_path, loader):
    """A closed store, reopened or snapshotted, gives the same rows (Requirement 3.13)."""
    path = tmp_path / "graph.rl"
    s = RelateStore(path, loader=loader)
    s.ensure_schema()
    s.write("upsert_items", _items(7))
    before = s.read("items_by_limit", {"limit": 100})
    s.close()

    snapshot_store(path, tmp_path / "snap" / "graph.rl")
    for target in (path, tmp_path / "snap" / "graph.rl"):
        r = RelateStore(target, read_only=True, loader=loader)
        try:
            assert r.read("items_by_limit", {"limit": 100}) == before
        finally:
            r.close()
    assert not (tmp_path / "snap" / "graph.rl.partial").exists()


def test_snapshot_of_missing_store_is_a_store_error(tmp_path):
    with pytest.raises(StoreError):
        relate_snapshot(tmp_path / "none.rl", tmp_path / "copy.rl")


def test_closed_store_rejects_calls(tmp_path, loader):
    s = RelateStore(tmp_path / "graph.rl", loader=loader)
    s.close()
    s.close()
    with pytest.raises(StoreError):
        s.read("item_count")
