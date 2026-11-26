"""Unit tests for the test-only fake adapter in ``tests/fakes/adapter.py``."""

from __future__ import annotations

import ast
import datetime
import json
from pathlib import Path

from tracehound.adapters.base import CitationContext, Unreadable, check_adapter
from tracehound.analyse.registry import ANALYSES, applies
from tracehound.cli import main
from tracehound.config import Window
from tracehound.errors import ExitCode
from tracehound.profiles import AccessNotes, SourceProfile
from tests.fakes.adapter import FAKE_ANALYSES, FakeAdapter, FakeRecord, document_id

SRC = Path(__file__).resolve().parents[3] / "src"

PROFILE = SourceProfile(key="alpha", name="Alpha Desk", adapter="fake", kind="desk", region=None,
                        domains=("alpha.test",), aliases=("Alpha Desk",), access=AccessNotes("open", "", 1.0))
WINDOW = Window(datetime.date(2030, 1, 1), datetime.date(2030, 1, 31))

RECORDS = [
    FakeRecord("alpha", "https://alpha.test/notes/2", "Second note", "2030-01-05", "Body two. More text.",
               cites=("https://alpha.test/notes/1", "https://records.test/filing")),
    FakeRecord("alpha", "https://alpha.test/notes/1", "First note", "2030-01-02", "Body one."),
    FakeRecord("alpha", "https://alpha.test/notes/old", "Old note", "2029-12-01", "Too early."),
    FakeRecord("alpha", "https://alpha.test/notes/locked", "Locked note", "2030-01-03", "Hidden.",
               unreadable="paywall"),
    FakeRecord("beta", "https://beta.test/notes/1", "Other desk", "2030-01-04", "Not alpha."),
    FakeRecord("records", "https://records.test/filing", "A filing", "2030-01-01", "Filed.", type="primary"),
]


def test_fake_adapter_passes_registration_checks():
    """The fake adapter passes every check against the real analysis registry (Requirements 5.6, 5.8)."""
    adapter = FakeAdapter()

    assert check_adapter(adapter) == []
    assert adapter.domain == "fake"
    assert "primary" in [t.name for t in adapter.document_types]
    assert adapter.citation_kinds == frozenset({"link"})


def test_fake_adapter_is_listed_under_the_fixture(fake_adapter, capsys):
    """With the fixture, `tracehound --json adapters` lists the fake adapter alone (Requirements 5.8, 5.10)."""
    code = main(["--json", "adapters"])

    envelope = json.loads(capsys.readouterr().out)
    assert code == ExitCode.OK
    assert envelope["result"]["rejected"] == []
    assert envelope["result"]["adapters"] == [{
        "name": "fake",
        "domain": "fake",
        "document_types": ["note", "digest", "primary"],
        "citation_kinds": ["link"],
        "analyses": sorted(FAKE_ANALYSES),
        "nouns": {"document": ["note", "notes"], "source": ["desk", "desks"]},
    }]
    assert isinstance(fake_adapter, FakeAdapter)


def test_applies_for_each_analysis():
    """An analysis applies to the fake adapter only when allowed and not limited to other domains (Requirement 5.8)."""
    adapter = FakeAdapter()
    expected = {"citations", "claims", "resolution", "rank", "timeline", "findings"}

    assert {spec.name for spec in ANALYSES if applies(spec, adapter)} == expected
    for spec in ANALYSES:
        if spec.name in {"tone", "language"}:
            assert not applies(spec, adapter)


def test_no_core_module_imports_the_test_fakes():
    """No module under src/ imports tests or tests.fakes (Requirement 5.6)."""
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            offenders += [f"{path}: {n}" for n in names if n == "tests" or n.startswith("tests.")]
    assert offenders == []


def test_discover_and_read_serve_in_memory_records():
    """Discovery keeps the profile's records in the window, ordered by date; reads give documents or reasons
    (Requirements 5.6, 5.8)."""
    adapter = FakeAdapter(RECORDS)

    found = adapter.discover(PROFILE, WINDOW, None, None, None, {}, None, None)

    assert [c.url for c in found.candidates] == [
        "https://alpha.test/notes/1", "https://alpha.test/notes/locked", "https://alpha.test/notes/2"]
    assert found.skipped_window == 1
    first, locked, second = (adapter.read(c, PROFILE, WINDOW, None) for c in found.candidates)
    assert isinstance(locked, Unreadable) and locked.reason == "paywall"
    assert first.id == document_id("https://alpha.test/notes/1")
    assert second.sentences == ("Second note", "Body two.", "More text.")


def test_find_citations_and_cited_documents():
    """Links resolve to corpus documents; cited URLs outside the corpus come back as reference metadata
    (Requirements 5.6, 5.8)."""
    adapter = FakeAdapter(RECORDS)
    found = adapter.discover(PROFILE, WINDOW, None, None, None, {}, None, None)
    docs = [d for d in (adapter.read(c, PROFILE, WINDOW, None) for c in found.candidates)
            if not isinstance(d, Unreadable)]
    ctx = CitationContext({d.canonical_url: d.id for d in docs}, {}, {}, (), None, None)

    citations = adapter.find_citations(docs[1], ctx)

    assert [(c.target_url, c.target, c.kind) for c in citations] == [
        ("https://alpha.test/notes/1", docs[0].id, "link"), ("https://records.test/filing", None, "link")]
    cited = adapter.cited_documents(citations, None)
    assert [(c.canonical_url, c.type, c.status) for c in cited] == [
        ("https://records.test/filing", "primary", "reference")]
