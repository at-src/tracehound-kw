"""Unit tests for the analysis registry (analyse/registry.py)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from tracehound.adapters.base import check_adapter, registered_analyses
from tracehound.analyse.registry import ANALYSES, analyses_for_stage, applies, describe_domains, skip_reason
from tracehound.runs import STAGES
from tests.unit.adapters.sample_adapters import SampleAdapter

DESIGN_TABLE = [
    ("citations", "cite", None, False, ("reach", "source_ranking", "citation_graph")),
    ("claims", "claims", None, True, ("first_reporter", "origin")),
    ("resolution", "resolve", None, False, ()),
    ("tone", "tone", frozenset({"news", "posts", "files"}), True, ("tone_by_source",)),
    ("language", "language", frozenset({"news", "posts", "files"}), False,
     ("claim_framing", "loaded_words", "unnamed_sources")),
    ("rank", "rank", None, False, ("source_ranking",)),
    ("timeline", "export", None, False, ("timeline_daily", "source_table", "documents")),
    ("event", "export", None, False, ("event_split",)),
    ("statements", "resolve", None, False, ("later_statements",)),
    ("region", "export", None, False, ("timeline_region", "region_compare")),
    ("findings", "export", None, False, ("findings",)),
]


@dataclass
class StubAdapter:
    domain: str
    analyses: frozenset[str]


def test_registry_matches_the_design_declarations():
    """Each analysis declares one name, one stage, its domains, model use and report sections (Requirement 6.1)."""
    got = [(a.name, a.stage, a.domains, a.uses_model, a.report_sections) for a in ANALYSES]
    assert got == DESIGN_TABLE
    assert len({a.name for a in ANALYSES}) == len(ANALYSES)
    assert all(a.stage in STAGES for a in ANALYSES)


def test_tone_and_language_apply_to_news_and_posts_only():
    """Tone and language declare exactly news and posts, so papers runs skip them (Requirement 6.4)."""
    for name in ("tone", "language"):
        spec = next(a for a in ANALYSES if a.name == name)
        assert spec.domains == frozenset({"news", "posts", "files"})
        assert not applies(spec, StubAdapter("papers", frozenset({name})))
        assert applies(spec, StubAdapter("news", frozenset({name})))


@pytest.mark.parametrize(("domain", "allowed", "expected"), [
    ("news", {"tone"}, True),
    ("posts", {"tone"}, True),
    ("papers", {"tone"}, False),     # domain not declared
    ("news", set(), False),          # adapter does not allow it
])
def test_applies_needs_domain_and_adapter_permission(domain, allowed, expected):
    """An analysis applies only when its domains allow the adapter's domain and the adapter allows it
    (Requirement 6.2)."""
    tone = next(a for a in ANALYSES if a.name == "tone")
    assert applies(tone, StubAdapter(domain, frozenset(allowed))) is expected


def test_core_analysis_applies_to_every_domain_when_allowed():
    """A core analysis (domains None) applies to any domain the adapter allows it for (Requirement 6.2)."""
    rank = next(a for a in ANALYSES if a.name == "rank")
    assert applies(rank, StubAdapter("anything", frozenset({"rank"})))
    assert not applies(rank, StubAdapter("anything", frozenset()))


def test_skip_reason_names_analysis_domains_and_run_domain():
    """The skip reason names the analysis, the domains it applies to and the run's domain (Requirement 6.3)."""
    tone = next(a for a in ANALYSES if a.name == "tone")
    rank = next(a for a in ANALYSES if a.name == "rank")
    assert skip_reason(tone, StubAdapter("papers", frozenset({"tone"}))) == \
        "tone applies to files, news and posts; this run uses papers"
    assert skip_reason(rank, StubAdapter("fake", frozenset())) == \
        "rank applies to every domain; this run uses fake, whose adapter does not allow rank"
    assert skip_reason(rank, StubAdapter("fake", frozenset({"rank"}))) is None


def test_describe_domains():
    """Domain sets are written in plain words for skip reasons (Requirement 6.3)."""
    assert describe_domains(None) == "every domain"
    assert describe_domains(frozenset({"news"})) == "news"
    assert describe_domains(frozenset({"posts", "news", "blogs"})) == "blogs, news and posts"


def test_analyses_for_stage():
    """Stages map to their declared analyses; stages without analyses get none (Requirement 6.1)."""
    assert [a.name for a in analyses_for_stage("resolve")] == ["resolution", "statements"]
    assert [a.name for a in analyses_for_stage("export")] == ["timeline", "event", "region", "findings"]
    assert analyses_for_stage("collect") == ()


def test_adapter_check_reads_the_registry():
    """Adapter registration reads the analysis registry by default, so allowed core analyses pass and
    analyses outside the adapter's domain are reported (Requirement 5.4)."""
    assert registered_analyses() == {a.name: a.domains for a in ANALYSES}
    assert check_adapter(SampleAdapter()) == []

    class PapersWithTone(SampleAdapter):
        domain = "papers"
        analyses = frozenset({"citations", "tone"})

    assert check_adapter(PapersWithTone()) == ["analysis_domains: do not apply to domain 'papers': tone"]
