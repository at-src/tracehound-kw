"""``GraphStore`` on top of the Relate embedded graph database (``relate-db``).

This is the only module that imports ``relate``. Callers reach it through
``tracehound.graph.interface.open_store`` and ``snapshot_store``.

Behaviour checked on relate-db 1.3.0 (``docs/reviews/relate-checks.md``):

- A store is one ``.rl`` file; the write-ahead log is kept inside it.
- A connection belongs to the thread that opened it.
- Any open connection, ``read_only=True`` included, blocks a writable open of
  the same file from any process. Relate reports this as
  ``OperationalError`` with ``kind = "StorageError"`` and a message starting
  ``storage locked:``. A missing store gives the same class and kind with a
  different message.
- A cursor can be listed once; its rows are ``relate.Record`` (a ``dict``).
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import relate

from tracehound.errors import StoreError, StoreLocked
from tracehound.graph.interface import (
    DEFAULT_BATCH_SIZE,
    QueryLoader,
    WriteStats,
    check_params,
    default_loader,
)

__all__ = ["RelateStore", "relate_snapshot"]

_LOCK_PREFIX = "storage locked:"
_STORAGE_KIND = "StorageError"


def _is_lock(exc: BaseException) -> bool:
    return (
        isinstance(exc, relate.OperationalError)
        and getattr(exc, "kind", None) == _STORAGE_KIND
        and str(exc).startswith(_LOCK_PREFIX)
    )


def _convert(exc: BaseException, path: Path, action: str) -> StoreError | StoreLocked:
    """Turn a Relate error into ``StoreLocked`` or ``StoreError`` carrying Relate's status code."""
    if _is_lock(exc):
        return StoreLocked(f"graph {path} is held by another connection")
    status = getattr(exc, "gql_status", None)
    kind = getattr(exc, "kind", None) or type(exc).__name__
    detail = f" (status {status})" if status else ""
    return StoreError(f"graph {path}: {action} failed: {kind}{detail}: {exc}",
                      code="store.relate", status=status)


def _is_retryable(exc: BaseException) -> bool:
    return getattr(exc, "retryable", None) is True


def _stats(cursor: Any) -> WriteStats:
    counters = getattr(cursor, "stats", None) or {}
    return WriteStats(
        nodes_created=int(counters.get("nodes_created", 0) or 0),
        relationships_created=int(counters.get("relationships_created", 0) or 0),
        properties_set=int(counters.get("properties_set", 0) or 0),
    )


def _add(a: WriteStats, b: WriteStats) -> WriteStats:
    return WriteStats(
        nodes_created=a.nodes_created + b.nodes_created,
        relationships_created=a.relationships_created + b.relationships_created,
        properties_set=a.properties_set + b.properties_set,
    )


_NO_WRITES = WriteStats(0, 0, 0)


class RelateStore:
    """One run's graph in one ``.rl`` file.

    ``loader`` picks the query files; the default is the package's own.
    """

    def __init__(self, path: Path, *, read_only: bool = False,
                 loader: QueryLoader | None = None) -> None:
        self.path = Path(path)
        self.read_only = read_only
        self.loader = loader if loader is not None else default_loader()
        self._in_transaction = False
        try:
            self._conn = relate.connect(str(self.path), read_only=read_only)
        except relate.Error as exc:
            raise _convert(exc, self.path, "open") from exc

    # -- helpers ---------------------------------------------------------

    def _connection(self) -> Any:
        if self._conn is None:
            raise StoreError(f"graph {self.path} is closed", code="store.closed")
        return self._conn

    def _execute(self, text: str, params: Mapping[str, Any] | None, action: str) -> tuple[list[dict[str, Any]], WriteStats]:
        """Run one statement on the open connection; consume the cursor before returning."""
        conn = self._connection()
        try:
            cursor = conn.execute(text, dict(params) if params else None)
            rows = [dict(row) for row in list(cursor)]
            return rows, _stats(cursor)
        except relate.Error as exc:
            raise _convert(exc, self.path, action) from exc

    def _committed(self, text: str, params: Mapping[str, Any] | None, action: str) -> tuple[list[dict[str, Any]], WriteStats]:
        """Run one statement in its own transaction, retrying once on a retryable conflict.

        Inside ``transaction()`` the statement joins the open transaction and
        is not retried; the enclosing block rolls back on failure.
        """
        if self._in_transaction:
            return self._execute(text, params, action)
        conn = self._connection()
        attempt = 0
        while True:
            conn.autocommit = False
            try:
                cursor = conn.execute(text, dict(params) if params else None)
                rows = [dict(row) for row in list(cursor)]
                stats = _stats(cursor)
                conn.commit()
                return rows, stats
            except relate.Error as exc:
                self._rollback_quietly()
                if attempt == 0 and _is_retryable(exc):
                    attempt += 1
                    continue
                raise _convert(exc, self.path, action) from exc
            except BaseException:
                self._rollback_quietly()
                raise
            finally:
                conn.autocommit = True

    def _rollback_quietly(self) -> None:
        try:
            self._connection().rollback()
        except relate.Error:
            pass

    # -- GraphStore ------------------------------------------------------

    def ensure_schema(self) -> None:
        """Apply every schema file in file-name order. Each uses ``IF NOT EXISTS``, so reruns are safe."""
        for info, text in self.loader.schema():
            check_params(info, {})
            self._committed(text, None, f"schema {info.name}")

    def write(self, query: str, rows: Sequence[Mapping[str, Any]], *,
              batch_size: int = DEFAULT_BATCH_SIZE) -> WriteStats:
        """Send ``rows`` to an ``UNWIND $rows`` query, at most ``batch_size`` rows per transaction.

        A failed batch is rolled back; batches committed before it stay.
        """
        if not isinstance(batch_size, int) or isinstance(batch_size, bool) or batch_size < 1:
            raise StoreError(f"batch size must be a positive integer, got {batch_size!r}",
                             code="store.batch_size")
        text = self.loader.for_write(query)
        rows = list(rows)
        total = _NO_WRITES
        for start in range(0, len(rows), batch_size):
            batch = [dict(row) for row in rows[start:start + batch_size]]
            _, stats = self._committed(text, {"rows": batch}, f"write {query}")
            total = _add(total, stats)
        return total

    def run(self, query: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        text = self.loader.for_run(query, params)
        return self._committed(text, params, f"query {query}")[0]

    def read(self, query: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        text = self.loader.for_read(query, params)
        return self._execute(text, params, f"query {query}")[0]

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group writes in one transaction. A nested block joins the outer one."""
        if self._in_transaction:
            yield
            return
        conn = self._connection()
        conn.autocommit = False
        self._in_transaction = True
        try:
            yield
            try:
                conn.commit()
            except relate.Error as exc:
                self._rollback_quietly()
                raise _convert(exc, self.path, "commit") from exc
        except BaseException:
            self._rollback_quietly()
            raise
        finally:
            self._in_transaction = False
            conn.autocommit = True

    def close(self) -> None:
        """Close the connection. Calling it again does nothing."""
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            conn.close()
        except relate.Error as exc:
            raise _convert(exc, self.path, "close") from exc

    def __enter__(self) -> RelateStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def relate_snapshot(source: Path, target: Path) -> None:
    """Copy a closed store's one ``.rl`` file to ``target``.

    The writer must be closed first. A file still held by a connection cannot
    be copied on Windows and raises ``StoreLocked``. The copy goes to a
    temporary name beside ``target`` and is then moved into place, so a failed
    copy leaves no partial ``target``.
    """
    source, target = Path(source), Path(target)
    if not source.is_file():
        raise StoreError(f"graph {source} does not exist", code="store.missing")
    if source.resolve() == target.resolve():
        raise StoreError(f"snapshot target {target} is the store itself", code="store.snapshot")
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    try:
        shutil.copyfile(source, partial)
        os.replace(partial, target)
    except PermissionError as exc:
        partial.unlink(missing_ok=True)
        raise StoreLocked(f"graph {source} is held by another connection") from exc
    except OSError as exc:
        partial.unlink(missing_ok=True)
        raise StoreError(f"snapshot of {source} to {target} failed: {exc}",
                         code="store.snapshot") from exc
