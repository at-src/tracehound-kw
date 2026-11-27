"""The analysis registry: each analysis declares its stage, domains, model use and report sections.

A stage runs an analysis only when ``applies`` is true for the run's adapter:
the analysis applies to every domain or names the adapter's domain, and the
adapter allows the analysis. Otherwise the stage records the analysis as
skipped with the reason from ``skip_reason``. The exporter shows a report
section only when every analysis that lists the section key ran.

Adding a domain means adding an adapter and, if an analysis should run for it,
adding the domain to that analysis's declaration here. No stage code changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tracehound.adapters.base import SourceAdapter

EVERY_DOMAIN = "every domain"


@dataclass(frozen=True)
class AnalysisSpec:
    """One analysis and what it declares."""

    name: str                          # "tone"
    stage: str                         # the subcommand that runs it
    domains: frozenset[str] | None     # None means every domain (core analyses)
    uses_model: bool
    report_sections: tuple[str, ...]   # section keys shown only when this analysis ran (the region keys are
                                       # the names of the saved queries that feed them)


# Tone and language read headlines, summaries and sentences, which news, posts and files data carry.
_NEWS_POSTS = frozenset({"news", "posts", "files"})

ANALYSES: tuple[AnalysisSpec, ...] = (
    AnalysisSpec("citations",  "cite",     None,        False, ("reach", "source_ranking", "citation_graph")),
    AnalysisSpec("claims",     "claims",   None,        True,  ("first_reporter", "origin")),
    AnalysisSpec("resolution", "resolve",  None,        False, ()),
    AnalysisSpec("tone",       "tone",     _NEWS_POSTS, True,  ("tone_by_source",)),
    AnalysisSpec("language",   "language", _NEWS_POSTS, False, ("claim_framing", "loaded_words", "unnamed_sources")),
    AnalysisSpec("rank",       "rank",     None,        False, ("source_ranking",)),
    AnalysisSpec("timeline",   "export",   None,        False, ("timeline_daily", "source_table", "documents")),
    AnalysisSpec("event",      "export",   None,        False, ("event_split",)),
    AnalysisSpec("statements", "resolve",  None,        False, ("later_statements",)),
    AnalysisSpec("region",     "export",   None,        False, ("timeline_region", "region_compare")),
    AnalysisSpec("findings",   "export",   None,        False, ("findings",)),
)


def analyses_for_stage(stage: str) -> tuple[AnalysisSpec, ...]:
    """The analyses a stage runs, in registry order (empty for stages that run no analysis)."""
    return tuple(spec for spec in ANALYSES if spec.stage == stage)


def applies(spec: AnalysisSpec, adapter: SourceAdapter) -> bool:
    """True when spec.domains is None or contains adapter.domain, and spec.name is in adapter.analyses."""
    in_domain = spec.domains is None or adapter.domain in spec.domains
    return in_domain and spec.name in adapter.analyses


def describe_domains(domains: frozenset[str] | None) -> str:
    """``"every domain"``, ``"news"``, ``"news and posts"``, ``"a, b and c"``."""
    if domains is None:
        return EVERY_DOMAIN
    names = sorted(domains)
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def skip_reason(spec: AnalysisSpec, adapter: SourceAdapter) -> str | None:
    """Why ``spec`` does not run for ``adapter``, or ``None`` when it applies.

    The reason names the analysis, the domains it applies to and the run's
    adapter domain (Requirement 6.3), for example
    ``"tone applies to news and posts; this run uses papers"``.
    """
    if applies(spec, adapter):
        return None
    reason = f"{spec.name} applies to {describe_domains(spec.domains)}; this run uses {adapter.domain}"
    if spec.domains is None or adapter.domain in spec.domains:
        reason += f", whose adapter does not allow {spec.name}"
    return reason


__all__ = [
    "ANALYSES", "EVERY_DOMAIN", "AnalysisSpec", "analyses_for_stage", "applies", "describe_domains",
    "skip_reason",
]
