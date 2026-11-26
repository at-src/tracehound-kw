"""Unit tests for the adapter registry and the ``adapters`` subcommand.

Entry points are simulated with real ``importlib.metadata.EntryPoint`` objects
that point at the sample adapters in ``sample_adapters``.
"""

from __future__ import annotations

import importlib.metadata
import json
import sys

import pytest

from tracehound.adapters import base
from tracehound.cli import main, registered_commands
from tracehound.config import default_adapter_lookup
from tracehound.errors import ExitCode
from tests.unit.adapters.sample_adapters import ANALYSES, SampleAdapter

MODULE = "tests.unit.adapters.sample_adapters"


def _point(name: str, attribute: str) -> importlib.metadata.EntryPoint:
    return importlib.metadata.EntryPoint(name=name, value=f"{MODULE}:{attribute}", group=base.ENTRY_POINT_GROUP)


@pytest.fixture(autouse=True)
def fresh_registry():
    """Each test starts and ends with no loaded base."""
    base.reset_registry()
    yield
    base.reset_registry()


@pytest.fixture
def installed(monkeypatch):
    """Install a registry built from the given entry points as the process registry."""

    def install(*points: importlib.metadata.EntryPoint) -> base.AdapterRegistry:
        loaded = base.load_registry(points, analyses=ANALYSES)
        monkeypatch.setattr(base, "_current", loaded)
        return loaded

    return install


def test_registry_is_filled_from_the_entry_point_group(monkeypatch):
    """With no entry points given, the registry reads only the tracehound.adapters group (Requirement 5.3)."""
    asked: list[dict] = []

    def entry_points(**kwargs):
        asked.append(kwargs)
        return [_point("samples", "SampleAdapter")]

    monkeypatch.setattr(importlib.metadata, "entry_points", entry_points)
    loaded = base.load_registry(analyses=ANALYSES)

    assert asked == [{"group": "tracehound.adapters"}]
    assert loaded.names() == ["samples"]
    assert isinstance(loaded.adapters["samples"], SampleAdapter)


def test_failing_adapters_are_left_out_with_their_reasons():
    """Adapters failing a check are left out with each reason; the others are kept (Requirement 5.5)."""
    loaded = base.load_registry([
        _point("samples", "SampleAdapter"),
        _point("broken", "BrokenAdapter"),
        _point("noprimary", "NoPrimaryAdapter"),
        _point("other", "OtherAdapter"),
    ], analyses=ANALYSES)

    assert loaded.names() == ["other", "samples"]
    assert sorted(loaded.rejected) == ["broken", "noprimary"]
    broken = loaded.rejected["broken"]
    assert [p.split(":", 1)[0] for p in broken.problems] == [
        "primary_type", "known_analyses", "analysis_domains", "known_citation_kinds"]
    assert broken.value == f"{MODULE}:BrokenAdapter"
    assert loaded.rejected["noprimary"].problems[0].startswith("primary_type:")


@pytest.mark.parametrize("attribute", ["raising_factory", "NOT_CALLABLE", "NoSuchName"])
def test_adapters_that_cannot_be_loaded_are_left_out(attribute):
    """An entry point that fails to import, is not callable or raises is left out with a load reason (Requirement 5.5)."""
    loaded = base.load_registry([_point("bad", attribute), _point("samples", "SampleAdapter")],
                                    analyses=ANALYSES)

    assert loaded.names() == ["samples"]
    assert loaded.rejected["bad"].problems[0].startswith("load:")


def test_duplicate_entry_point_names_are_both_left_out():
    """Two entry points with one name leave that name out, naming both values (Requirement 5.5)."""
    loaded = base.load_registry([_point("samples", "SampleAdapter"), _point("samples", "OtherAdapter")],
                                    analyses=ANALYSES)

    assert loaded.names() == []
    problem = loaded.rejected["samples"].problems[0]
    assert problem.startswith("name:") and "SampleAdapter" in problem and "OtherAdapter" in problem


def test_get_adapter_returns_the_registered_adapter(installed):
    """get_adapter returns the registered adapter, and REJECTED lists left-out adapters (Requirements 5.3, 5.5)."""
    loaded = installed(_point("samples", "SampleAdapter"), _point("noprimary", "NoPrimaryAdapter"))

    assert base.get_adapter("samples") is loaded.adapters["samples"]
    assert list(base.REJECTED) == ["noprimary"]
    assert base.REJECTED["noprimary"][0].startswith("primary_type:")


def test_get_adapter_unknown_name_lists_registered_names(installed):
    """An unknown name raises UnknownAdapter naming it and the registered adapters (Requirement 5.9)."""
    installed(_point("samples", "SampleAdapter"), _point("other", "OtherAdapter"))

    with pytest.raises(base.UnknownAdapter) as caught:
        base.get_adapter("blogs")

    assert caught.value.registered == ("other", "samples")
    assert "'blogs'" in str(caught.value) and "other, samples" in str(caught.value)


def test_config_lookup_uses_the_registry(installed):
    """The run configuration's default lookup finds registered adapters and gives None otherwise (Requirement 5.9)."""
    loaded = installed(_point("samples", "SampleAdapter"))

    assert default_adapter_lookup("samples") is loaded.adapters["samples"]
    assert default_adapter_lookup("blogs") is None


def test_adapters_is_a_registered_subcommand():
    """`adapters` is among the built-in subcommands (Requirement 1.12)."""
    assert "adapters" in registered_commands()
    assert "tracehound.adapters.base" in sys.modules


def test_adapters_json_lists_every_adapter_sorted(installed, capsys):
    """`tracehound --json adapters` lists each adapter by name with its fields, sorted (Requirements 1.12, 5.10)."""
    installed(_point("samples", "SampleAdapter"), _point("other", "OtherAdapter"), _point("broken", "BrokenAdapter"))

    code = main(["--json", "adapters"])

    envelope = json.loads(capsys.readouterr().out)
    assert code == envelope["exit_code"] == ExitCode.OK
    assert envelope["command"] == "adapters"
    assert envelope["result"]["adapters"] == [
        {
            "name": "other",
            "domain": "news",
            "document_types": ["note", "primary"],
            "citation_kinds": ["credit", "link"],
            "analyses": ["citations", "tone"],
            "nouns": {"document": ["note", "notes"], "source": ["writer", "writers"]},
        },
        {
            "name": "samples",
            "domain": "samples",
            "document_types": ["note", "primary"],
            "citation_kinds": ["credit", "link"],
            "analyses": ["citations", "rank"],
            "nouns": {"document": ["note", "notes"], "source": ["writer", "writers"]},
        },
    ]
    assert [r["name"] for r in envelope["result"]["rejected"]] == ["broken"]
    assert len(envelope["warnings"]) == 1 and "'broken'" in envelope["warnings"][0]


def test_adapters_plain_text_lists_the_same_fields(installed, capsys):
    """Plain `tracehound adapters` prints one line per adapter with the same fields (Requirements 1.12, 5.10)."""
    installed(_point("samples", "SampleAdapter"))

    code = main(["adapters"])

    out = capsys.readouterr().out
    assert code == ExitCode.OK
    assert out == ("samples\tdomain: samples\tdocument types: note, primary"
                   "\tcitation kinds: credit, link\tanalyses: citations, rank\n")


def test_adapters_with_none_registered(installed, capsys):
    """With an empty entry-point group the subcommand lists no adapters and exits OK (Requirement 5.10)."""
    installed()

    assert main(["--json", "adapters"]) == ExitCode.OK
    assert json.loads(capsys.readouterr().out)["result"] == {"adapters": [], "rejected": []}
