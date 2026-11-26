"""Unit tests for the graph store interface and query loader (graph/interface.py)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

import tracehound
from tracehound.errors import ExitCode, StoreError, StoreLocked, exit_code_for
from tracehound.graph import interface
from tracehound.graph.interface import QueryInfo, QueryLoader, check_params

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GOOD = FIXTURES / "queries"
BAD = FIXTURES / "queries_bad"
PACKAGE = Path(tracehound.__file__).resolve().parent


@pytest.fixture
def loader() -> QueryLoader:
    return QueryLoader(GOOD)


def test_store_errors_are_the_errors_module_types():
    """StoreLocked and StoreError are re-exported, mapping to LOCKED and ERROR (Requirement 3.11)."""
    assert interface.StoreLocked is StoreLocked
    assert interface.StoreError is StoreError
    assert exit_code_for(interface.StoreLocked("held")) is ExitCode.LOCKED
    assert exit_code_for(interface.StoreError("failed")) is ExitCode.ERROR


def test_load_returns_text_of_the_named_file(loader):
    """A name loads exactly the file of that name (Requirement 3.2)."""
    assert loader.load("item_count") == (GOOD / "item_count.cypher").read_text(encoding="utf-8")


def test_header_is_parsed(loader):
    """returns:/does:, params: and mode: lines are read from the header (Requirement 3.16)."""
    assert loader.info("items_by_limit") == QueryInfo(
        name="items_by_limit", header="one row per Item: key, ordered by key",
        params=("limit",), mode="read")
    assert loader.info("rename_item").params == ("key", "label")
    assert loader.info("upsert_items").header == "merges Item nodes from $rows"
    assert loader.info("item_count").params == ()


@pytest.mark.parametrize("name", ["missing_query", "schema", "../queries/item_count",
                                  "item_count.cypher", "", "ITEM COUNT"])
def test_unknown_name_raises_key_error_naming_it(loader, name):
    """A name that matches no query file raises KeyError naming it (Requirement 3.4)."""
    with pytest.raises(KeyError) as caught:
        loader.load(name)
    assert caught.value.args == (name,)


class _UntouchableRoot:
    """A query root that fails the test if the loader looks anything up in it."""

    def joinpath(self, *parts):
        raise AssertionError(f"loader looked up {parts!r}")


@pytest.mark.parametrize("name", ["item_count\n", "item_count\r\n", "../item_count"])
def test_invalid_name_is_refused_before_any_file_lookup(name):
    """A name that is not wholly letters, digits and '_' (a trailing newline included) raises KeyError
    before the loader looks for a file (Requirement 3.4)."""
    with pytest.raises(KeyError) as caught:
        QueryLoader(_UntouchableRoot()).load(name)
    assert caught.value.args == (name,)


def test_package_loader_unknown_name_raises_key_error():
    """The package-resources loader raises KeyError for an unknown name (Requirements 3.2, 3.4)."""
    with pytest.raises(KeyError):
        interface.load_query("no_such_query_file")


def test_package_query_files_all_parse():
    """Every packaged query file has a valid header (Requirement 3.16)."""
    infos = interface.list_queries()
    assert [i.name for i in infos] == sorted(i.name for i in infos)
    interface.schema_queries()


def test_list_is_ordered_by_name(loader):
    """list returns every top-level query file, ordered by name, without schema files (Requirement 3.2)."""
    assert [i.name for i in loader.list()] == [
        "item_count", "items_by_limit", "rename_item", "upsert_items"]
    assert {i.name: i.mode for i in loader.list()}["upsert_items"] == "write"


def test_schema_files_in_file_name_order(loader):
    """Schema files come back in file-name order with their text (Requirement 3.10)."""
    schema = loader.schema()
    assert [info.name for info, _ in schema] == ["01_item_key", "02_item_label"]
    assert all(info.mode == "write" for info, _ in schema)
    assert "CONSTRAINT" in schema[0][1]


@pytest.mark.parametrize(("name", "line"), [
    ("no_header", "'returns:' or 'does:'"),
    ("no_returns", "'returns:' or 'does:'"),
    ("no_params", "'params:'"),
    ("no_mode", "'mode:'"),
    ("bad_mode", "'mode:'"),
    ("bad_params", "'params:'"),
])
def test_bad_header_names_file_and_line(name, line):
    """A missing or invalid header line raises an error naming the file and the line (Requirement 3.16)."""
    bad = QueryLoader(BAD)
    with pytest.raises(StoreError) as caught:
        bad.for_run(name, {})
    assert f"{name}.cypher" in caught.value.message
    assert line in caught.value.message
    assert caught.value.code == "store.query_header"


def test_list_raises_on_a_bad_file():
    """Listing query files checks every header (Requirement 3.16)."""
    with pytest.raises(StoreError):
        QueryLoader(BAD).list()


def test_params_match_passes(loader):
    """Equal parameter sets pass the check (Requirement 3.3)."""
    assert loader.for_read("items_by_limit", {"limit": 5}) == loader.load("items_by_limit")
    assert loader.for_read("item_count", None) == loader.load("item_count")
    assert loader.for_run("rename_item", {"key": "a", "label": "b"})
    assert loader.for_write("upsert_items")


def test_params_mismatch_names_every_missing_and_extra():
    """Missing and extra parameters are all named in the error (Requirement 3.3)."""
    info = QueryInfo(name="q", header="x", params=("a", "b", "c"), mode="read")
    with pytest.raises(StoreError) as caught:
        check_params(info, {"a": 1, "x": 2, "y": 3})
    message = caught.value.message
    assert "query q" in message
    assert "missing $b, $c" in message
    assert "extra $x, $y" in message
    assert caught.value.code == "store.query_params"


def test_params_missing_for_run(loader):
    """A plain-parameter query with a missing parameter is refused (Requirement 3.3)."""
    with pytest.raises(StoreError, match=r"missing \$label"):
        loader.for_run("rename_item", {"key": "a"})


def test_write_refuses_query_without_rows(loader):
    """write needs a query declaring exactly $rows (Requirement 3.3)."""
    with pytest.raises(StoreError, match=r"missing \$key, \$label; extra \$rows"):
        loader.for_write("rename_item")


def test_read_refuses_write_query(loader):
    """A write-mode query passed to read raises an error naming it (Requirement 3.17)."""
    with pytest.raises(StoreError) as caught:
        loader.for_read("rename_item", {"key": "a", "label": "b"})
    assert "rename_item" in caught.value.message
    assert caught.value.code == "store.query_mode"


def test_unknown_backend_is_refused(tmp_path):
    """open_store and snapshot_store refuse an unknown backend without touching the path (Requirement 3.1)."""
    with pytest.raises(StoreError, match="unknown graph store backend"):
        interface.open_store(tmp_path / "graph.rl", backend="nope")
    with pytest.raises(StoreError, match="unknown graph store backend"):
        interface.snapshot_store(tmp_path / "a.rl", tmp_path / "b.rl", backend="nope")
    assert list(tmp_path.iterdir()) == []


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_only_store_modules_import_relate():
    """Only graph/interface.py and graph/relate_store.py import relate, and only
    graph/interface.py imports graph/relate_store.py (Requirement 3.1)."""
    store_modules = {PACKAGE / "graph" / "interface.py", PACKAGE / "graph" / "relate_store.py"}
    for path in PACKAGE.rglob("*.py"):
        imports = _imports(path)
        if path not in store_modules:
            assert not any(n == "relate" or n.startswith("relate.") for n in imports), path
        if path != PACKAGE / "graph" / "interface.py":
            assert not any("relate_store" in n for n in imports), path


def test_interface_import_does_not_load_relate():
    """Importing the interface does not import the backend or relate (Requirement 3.1)."""
    code = ("import sys, tracehound.graph.interface; "
            "print('relate' in sys.modules, 'tracehound.graph.relate_store' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False False"
