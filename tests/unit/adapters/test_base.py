"""Unit tests for the adapter interface's registration checks (``check_adapter``)."""

from __future__ import annotations

import dataclasses

import pytest

from tracehound.adapters.base import (
    CITATION_KINDS,
    OPERATIONS,
    DocumentType,
    Nouns,
    UnknownAdapter,
    Unreadable,
    check_adapter,
)
from tracehound.errors import ExitCode, UsageError, exit_code_for
from tests.unit.adapters.sample_adapters import (
    ANALYSES,
    BrokenAdapter,
    NoPrimaryAdapter,
    OtherAdapter,
    SampleAdapter,
)


def _checks(problems: list[str]) -> list[str]:
    return [p.split(":", 1)[0] for p in problems]


def test_a_complete_adapter_passes_every_check():
    """An adapter with the five attributes and eight operations passes (Requirements 5.1, 5.2, 5.4)."""
    assert check_adapter(SampleAdapter(), analyses=ANALYSES) == []
    assert check_adapter(OtherAdapter(), analyses=ANALYSES) == []


def test_document_types_must_include_primary():
    """An adapter without a `primary` document type fails the primary_type check (Requirement 5.4)."""
    assert _checks(check_adapter(NoPrimaryAdapter(), analyses=ANALYSES)) == ["primary_type"]


def test_every_failed_check_is_reported_by_name():
    """Unknown analyses, analyses outside the domain and unknown citation kinds are each named (Requirements 5.4, 5.5)."""
    problems = check_adapter(BrokenAdapter(), analyses=ANALYSES)

    assert _checks(problems) == ["primary_type", "known_analyses", "analysis_domains", "known_citation_kinds"]
    assert "astrology" in problems[1]
    assert "tone" in problems[2] and "'samples'" in problems[2]
    assert "hug" in problems[3]


def test_analyses_are_unknown_without_a_registry_entry():
    """An allowed analysis that the analysis registry does not hold fails known_analyses (Requirement 5.4)."""
    assert _checks(check_adapter(SampleAdapter(), analyses={})) == ["known_analyses"]


def test_analysis_for_every_domain_is_allowed_for_any_domain():
    """An analysis declared for every domain (None) passes analysis_domains for any domain (Requirement 5.4)."""
    adapter = SampleAdapter()
    adapter.domain = "anything"
    assert check_adapter(adapter, analyses=ANALYSES) == []


def test_missing_attributes_and_operations_are_named():
    """Each missing attribute and every missing operation is reported (Requirements 5.1, 5.2)."""

    class Empty:
        pass

    problems = check_adapter(Empty(), analyses=ANALYSES)

    assert _checks(problems) == ["domain", "document_types", "analyses", "citation_kinds", "nouns", "operations"]
    assert all(op in problems[-1] for op in OPERATIONS)


@pytest.mark.parametrize(
    ("attribute", "value", "check"),
    [
        ("domain", "  ", "domain"),
        ("document_types", [DocumentType("primary", False, "p")], "document_types"),
        ("document_types", (DocumentType("primary", False, "p"), DocumentType("primary", False, "q")),
         "document_types"),
        ("analyses", ["citations"], "analyses"),
        ("citation_kinds", "link", "citation_kinds"),
        ("nouns", Nouns(("note",), ("writer", "writers")), "nouns"),
        ("read", "not callable", "operations"),
    ],
)
def test_malformed_attributes_are_rejected(attribute, value, check):
    """A malformed attribute or a non-callable operation fails the check named after it (Requirements 5.1, 5.2)."""
    adapter = SampleAdapter()
    setattr(adapter, attribute, value)
    assert _checks(check_adapter(adapter, analyses=ANALYSES)) == [check]


def test_citation_kinds_are_the_kinds_cites_stores():
    """The known kinds are the CITES kinds of the graph (Requirement 5.4)."""
    assert CITATION_KINDS == {"link", "credit", "first_credit", "reference"}


def test_unreadable_defaults():
    """An unreadable result carries its reason; fetch result and archive flag are optional (Requirement 5.2)."""
    miss = Unreadable(candidate=None, reason="robots")
    assert miss.fetch_result is None and miss.archive_missed is False
    with pytest.raises(dataclasses.FrozenInstanceError):
        miss.reason = "ok"  # type: ignore[misc]


def test_unknown_adapter_is_a_usage_error_and_a_key_error():
    """An unknown adapter name exits USAGE and lists the registered names (Requirement 5.9)."""
    exc = UnknownAdapter("blogs", ["news", "papers"])

    assert isinstance(exc, KeyError) and isinstance(exc, UsageError)
    assert exit_code_for(exc) == ExitCode.USAGE
    assert str(exc) == "no adapter named 'blogs' is registered; registered adapters: news, papers"
