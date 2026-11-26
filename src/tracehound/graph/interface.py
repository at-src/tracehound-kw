"""The graph store interface: the only way any module touches the database.

Callers name queries; they never pass Cypher text. Every query lives in one
``.cypher`` file under ``graph/queries/`` and starts with a header comment::

    // returns: one row per claim: key, label, first document id
    // params: $limit
    // mode: read

The header has a ``returns:`` or ``does:`` line, a ``params:`` line listing the
``$names`` the query takes (``none`` or empty for no parameters) and a
``mode:`` line that is ``read`` or ``write``. Schema statements live in
``queries/schema/``, one per file, and are applied in file-name order.

Backends implement ``GraphStore`` and use ``QueryLoader`` to fetch query text,
so the header, the parameter-set check and the read-only check are the same for
every backend and happen before anything is sent to the graph.

Modules import this module, never ``relate_store.py``. This module does not
import ``relate``; ``open_store`` and ``snapshot_store`` import the backend only
when called.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from tracehound.errors import StoreError, StoreLocked

__all__ = [
    "GraphStore",
    "QueryInfo",
    "QueryLoader",
    "StoreError",
    "StoreLocked",
    "WriteStats",
    "list_queries",
    "load_query",
    "open_memory_store",
    "open_store",
    "schema_queries",
    "snapshot_store",
]

QUERY_SUFFIX = ".cypher"
SCHEMA_DIR = "schema"
MODES = ("read", "write")
DEFAULT_BACKEND = "relate"
DEFAULT_BATCH_SIZE = 500

_NAME = re.compile(r"^[A-Za-z0-9_]+$")
_HEADER_LINE = re.compile(r"^//\s*([A-Za-z_]+)\s*:(.*)$")
_PARAM = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)$")


@dataclass(frozen=True)
class WriteStats:
    """Counts reported by a write."""

    nodes_created: int
    relationships_created: int
    properties_set: int


@dataclass(frozen=True)
class QueryInfo:
    """One query file's header: name, what it returns or does, parameters and mode."""

    name: str
    header: str                 # text of the returns: or does: line
    params: tuple[str, ...]     # parameter names without "$", sorted
    mode: str                   # "read" or "write"

    @property
    def is_write(self) -> bool:
        return self.mode == "write"


@runtime_checkable
class GraphStore(Protocol):
    """What every backend provides. Results are plain lists of dicts."""

    def ensure_schema(self) -> None:
        """Create constraints and indexes from queries/schema/*.cypher. Safe to call repeatedly."""

    def write(self, query: str, rows: Sequence[Mapping[str, Any]], *,
              batch_size: int = DEFAULT_BATCH_SIZE) -> WriteStats:
        """Run a named UNWIND $rows write query in batches inside one transaction per batch."""

    def run(self, query: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """Run a named write query that takes plain parameters (no $rows), return its rows as a list."""

    def read(self, query: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """Run a named read query, return its rows as a list (cursor already consumed)."""

    def transaction(self) -> AbstractContextManager[None]:
        """Group several writes; commit on success, roll back on exception."""

    def close(self) -> None:
        """Close the store."""


def parse_header(name: str, text: str) -> QueryInfo:
    """Parse the header comment of query file ``name`` (Requirement 3.16).

    The header is the run of ``//`` lines at the top of the file. Raises
    ``StoreError`` naming the file and the missing or invalid line.
    """
    fields: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if fields:
                break
            continue
        if not line.startswith("//"):
            break
        match = _HEADER_LINE.match(line)
        if match:
            key = match.group(1).lower()
            if key in fields:
                raise StoreError(f"query file {name}{QUERY_SUFFIX}: duplicate '{key}:' line",
                                 code="store.query_header")
            fields[key] = match.group(2).strip()

    def fail(problem: str) -> StoreError:
        return StoreError(f"query file {name}{QUERY_SUFFIX}: {problem}", code="store.query_header")

    if "returns" in fields and "does" in fields:
        raise fail("header has both 'returns:' and 'does:' lines; use one")
    header = fields.get("returns", fields.get("does"))
    if header is None:
        raise fail("header lacks a 'returns:' or 'does:' line")
    if not header:
        raise fail("'returns:' or 'does:' line is empty")
    if "params" not in fields:
        raise fail("header lacks a 'params:' line")
    if "mode" not in fields:
        raise fail("header lacks a 'mode:' line")
    mode = fields["mode"]
    if mode not in MODES:
        raise fail(f"invalid 'mode:' line {mode!r}; must be 'read' or 'write'")
    params = _parse_params(fields["params"], fail)
    return QueryInfo(name=name, header=header, params=params, mode=mode)


def _parse_params(value: str, fail) -> tuple[str, ...]:
    if value.lower() in ("", "none"):
        return ()
    names: set[str] = set()
    for token in re.split(r"[,\s]+", value):
        if not token:
            continue
        match = _PARAM.match(token)
        if not match:
            raise fail(f"invalid 'params:' line: {token!r} is not a $name")
        names.add(match.group(1))
    return tuple(sorted(names))


def check_params(info: QueryInfo, passed: Mapping[str, Any] | None) -> None:
    """Raise ``StoreError`` unless the passed names equal the header's (Requirement 3.3).

    The message names every missing and every extra parameter.
    """
    given = set(passed or {})
    declared = set(info.params)
    if given == declared:
        return
    parts = []
    missing = sorted(declared - given)
    extra = sorted(given - declared)
    if missing:
        parts.append("missing " + ", ".join(f"${p}" for p in missing))
    if extra:
        parts.append("extra " + ", ".join(f"${p}" for p in extra))
    raise StoreError(f"query {info.name}: parameters do not match its header: " + "; ".join(parts),
                     code="store.query_params")


class QueryLoader:
    """Loads and checks query files under one root (package resources by default).

    Backends call ``for_read``, ``for_run`` and ``for_write`` to get the text to
    send; each check happens before the backend touches the graph.
    """

    def __init__(self, root: Traversable | Path | None = None) -> None:
        self.root: Traversable | Path = (
            root if root is not None else resources.files("tracehound.graph").joinpath("queries")
        )

    def _file(self, directory: Traversable | Path, name: str) -> Traversable | Path:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise KeyError(name)
        candidate = directory.joinpath(name + QUERY_SUFFIX)
        if not candidate.is_file():
            raise KeyError(name)
        return candidate

    def _read(self, directory: Traversable | Path, name: str) -> tuple[QueryInfo, str]:
        text = self._file(directory, name).read_text(encoding="utf-8")
        return parse_header(name, text), text

    def load(self, name: str) -> str:
        """Text of ``queries/<name>.cypher``; unknown name raises ``KeyError`` (Requirements 3.2, 3.4)."""
        return self._read(self.root, name)[1]

    def info(self, name: str) -> QueryInfo:
        """Header of ``queries/<name>.cypher``; unknown name raises ``KeyError``."""
        return self._read(self.root, name)[0]

    def list(self) -> list[QueryInfo]:
        """Header of every top-level query file, ordered by name."""
        names = sorted(
            entry.name[: -len(QUERY_SUFFIX)]
            for entry in self.root.iterdir()
            if entry.is_file() and entry.name.endswith(QUERY_SUFFIX)
        )
        return [self.info(name) for name in names]

    def schema(self) -> list[tuple[QueryInfo, str]]:
        """Every ``queries/schema/*.cypher`` file in file-name order, as (header, text)."""
        directory = self.root.joinpath(SCHEMA_DIR)
        if not directory.is_dir():
            return []
        names = sorted(
            entry.name[: -len(QUERY_SUFFIX)]
            for entry in directory.iterdir()
            if entry.is_file() and entry.name.endswith(QUERY_SUFFIX)
        )
        return [self._read(directory, name) for name in names]

    def for_read(self, name: str, params: Mapping[str, Any] | None) -> str:
        """Text of a read query after the mode and parameter checks (Requirements 3.3, 3.17)."""
        info, text = self._read(self.root, name)
        if info.is_write:
            raise StoreError(f"query {name} is a write query and cannot be run by read",
                             code="store.query_mode")
        check_params(info, params)
        return text

    def for_run(self, name: str, params: Mapping[str, Any] | None) -> str:
        """Text of a plain-parameter query after the parameter check (Requirement 3.3)."""
        info, text = self._read(self.root, name)
        check_params(info, params)
        return text

    def for_write(self, name: str) -> str:
        """Text of an ``UNWIND $rows`` query after checking it declares only ``$rows`` (Requirement 3.3)."""
        info, text = self._read(self.root, name)
        check_params(info, {"rows": None})
        return text


_default_loader: QueryLoader | None = None


def default_loader() -> QueryLoader:
    """The loader over the package's own query files."""
    global _default_loader
    if _default_loader is None:
        _default_loader = QueryLoader()
    return _default_loader


def load_query(name: str) -> str:
    """Read queries/<name>.cypher from package resources (importlib.resources). Unknown name raises KeyError."""
    return default_loader().load(name)


def list_queries() -> list[QueryInfo]:
    """Name, header comment, parameter names, read or write, for every query file."""
    return default_loader().list()


def schema_queries() -> list[tuple[QueryInfo, str]]:
    """The schema query files with their text, in the order ``ensure_schema`` applies them."""
    return default_loader().schema()


def _unknown_backend(backend: str) -> StoreError:
    return StoreError(f"unknown graph store backend {backend!r}", code="store.backend")


def open_store(path: Path, *, read_only: bool = False, backend: str = DEFAULT_BACKEND) -> GraphStore:
    """Factory. The only place that chooses a backend."""
    if backend == "relate":
        from tracehound.graph.relate_store import RelateStore

        return RelateStore(Path(path), read_only=read_only)
    raise _unknown_backend(backend)


def open_memory_store(*, backend: str = DEFAULT_BACKEND) -> GraphStore:
    """A writable store that lives in memory and is gone when closed, for work that must not touch a run's graph."""
    if backend == "relate":
        from tracehound.graph.relate_store import RelateStore

        return RelateStore(Path(":memory:"))
    raise _unknown_backend(backend)


def snapshot_store(source: Path, target: Path, *, backend: str = DEFAULT_BACKEND) -> None:
    """Write a complete, consistent copy of a closed store to target. The backend decides how.

    For Relate the store is the single ``.rl`` file, which also holds its
    write-ahead log; no side file exists. The file is copied to ``target``
    after the writing connection has closed. Never call this while any
    connection holds the store."""
    if backend == "relate":
        from tracehound.graph.relate_store import relate_snapshot

        relate_snapshot(Path(source), Path(target))
        return
    raise _unknown_backend(backend)
