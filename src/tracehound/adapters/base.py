"""The adapter interface: every domain-specific decision sits behind it.

tracehound's core (collection driver, citation core, claims, tone, ranking,
export) is the same for every domain. What differs between domains (how
documents are found and read, who published them, which copies count once,
how citations are found) is supplied by one adapter per domain. The core
imports only this module; it never imports an adapter's own module.

Attributes an adapter declares
------------------------------

``domain``
    A non-empty domain name, for example ``"news"`` or ``"papers"``. Analyses
    declare the domains they apply to by this name.
``document_types``
    A tuple of ``DocumentType`` values (name, counted flag, description). It
    must include a type named ``primary``: a primary document (a filing, a
    statement, a dataset) that coverage cites but that is not itself counted.
``analyses``
    The set of analysis names from the analysis registry
    (``tracehound.analyse.registry``) that this adapter allows. An analysis
    runs for a run only when the adapter allows it and the analysis applies to
    the adapter's domain.
``citation_kinds``
    The set of ``CITES`` kinds the adapter writes, a subset of
    ``CITATION_KINDS`` (``link``, ``credit``, ``first_credit``, ``reference``).
``nouns``
    A ``Nouns`` value: the singular and plural nouns the report uses for the
    adapter's documents and sources, for example ``("story", "stories")`` and
    ``("outlet", "outlets")``.

Operations an adapter provides
------------------------------

``check_profile(raw, path) -> list[str]``
    Problems with the adapter-specific part of one source profile; empty when
    valid. Each problem should start with the field it concerns, as in
    ``"discovery.sitemaps: must be a list of URLs"``; the profile checker turns
    that ``field: message`` prefix into the problem's field.
``check_settings(raw) -> list[str]``
    Problems with the ``[adapter]`` table of ``run.toml``; empty when valid.
``discover(profile, window, subject, settings, relevance, adapter_settings, fetcher, known)``
    Candidates for one source profile and date window, using only the source's
    own listings or index. ``known`` lets ``update`` skip documents already in
    the graph.
``read(candidate, profile, window, fetcher)``
    One candidate read into an extracted document, or an ``Unreadable`` result
    with the reason.
``source_for(doc, profile)``
    The source that published a document (the outlet for news; the author or
    lab for papers).
``dedup_rules()``
    Adapter rules for the copy collapser, applied after the core's
    canonical-URL rule and before near-duplicate text.
``find_citations(doc, ctx)``
    Citations from one document, given a ``CitationContext``.
``cited_documents(citations, fetcher)``
    Metadata, as ``CitedDocument`` values, for cited documents that are not
    collected. May return an empty list.

Optional operations
-------------------

The core calls these only when the adapter defines them (``getattr``); the
registration checks do not require them.

``citation_details(documents, fetcher, settings, profiles=None) -> list[CitationDetail]``
    Called by the ``cite`` stage after reference citations are written.
    ``documents`` holds one mapping per counted document that has reference
    citations: ``id``, ``external_ids`` and ``references`` (target document
    id -> the target's external ids). ``settings`` is the run's ``[adapter]``
    table and ``profiles`` the source profiles of the run's adapter, by key.
    Returns a ``CitationDetail`` (purpose, influence flag, citation contexts)
    for each reference citation the adapter could label; it never raises for
    a failed request, and a citation without a detail is left as it is.

Every network read goes through the shared fetcher passed to ``discover``,
``read``, ``cited_documents`` and ``citation_details``; an adapter never opens connections itself.

Registration
------------

Adapters are registered under the ``tracehound.adapters`` entry-point group.
The entry-point name is the adapter name used in ``run.adapter`` and in source
profiles; the value points to a callable that takes no arguments and returns
the adapter. tracehound's own adapters are registered the same way::

    [project.entry-points."tracehound.adapters"]
    blogs = "tracehound_blogs.adapter:BlogsAdapter"

The registry lives in this module. ``load_registry`` reads the entry-point
group and runs ``check_adapter`` on every adapter it loads. An adapter that
cannot be loaded, or fails any check, is left out of the registry with every
failed check reported by name (``REJECTED``); every other adapter is kept. Two
entry points with the same name are both left out, since neither can be chosen
over the other. ``get_adapter`` looks a registered adapter up by name.

The ``adapters`` subcommand (``adapters_command``) lists the registered
adapters, sorted by name, with their domain, document types, citation kinds
and analyses, and reports each adapter that was left out with its reasons.

This is the only module under ``tracehound.adapters`` that the core imports.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import importlib.util
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeAlias

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import UsageError

if TYPE_CHECKING:
    from tracehound.config import (
        CitedSourceName,
        CollectSettings,
        PrimarySettings,
        RelevanceSettings,
        Subject,
        Window,
    )
    from tracehound.profiles import SourceProfile

Domain: TypeAlias = str

# Types defined by later parts of the core. They are named here so the
# signatures below read as the design states them.
Candidate: TypeAlias = Any          # a discovered candidate (tracehound.collect)
ExtractedDocument: TypeAlias = Any  # an extracted document (tracehound.collect)
FetchResult: TypeAlias = Any        # the result of one fetch (tracehound.collect.fetch)
Fetcher: TypeAlias = Any            # the shared fetcher (tracehound.collect.fetch)
DiscoveryResult: TypeAlias = Any    # candidates and per-method counts (tracehound.collect)
KnownDocuments: TypeAlias = Any     # documents already in the graph, for update (tracehound.collect)
SourceRow: TypeAlias = Any          # a Source row for the graph (tracehound.collect)
DedupRule: TypeAlias = Any          # a copy-collapsing rule (tracehound.collect)
Citation: TypeAlias = Any           # one citation found in a document (tracehound.analyse.citations)
SourceNameMatcher: TypeAlias = Any  # source-name matcher built by the core (tracehound.analyse.citations)

# The kinds the graph stores on CITES relationships.
CITATION_KINDS: frozenset[str] = frozenset({"link", "credit", "first_credit", "reference"})

PRIMARY_TYPE = "primary"

# The eight operations every adapter provides.
OPERATIONS: tuple[str, ...] = (
    "check_profile",
    "check_settings",
    "discover",
    "read",
    "source_for",
    "dedup_rules",
    "find_citations",
    "cited_documents",
)

ANALYSIS_REGISTRY_MODULE = "tracehound.analyse.registry"


@dataclass(frozen=True)
class ApiLimits:
    """How fast an adapter may call a source's API. The limits come from the run's ``[adapter]`` table, set by
    the user or by their agent after the user confirms; profiles state no numbers."""

    min_interval_seconds: float
    max_per_run: int | None
    api_terms: bool          # the profile declares the API is governed by its own terms, not robots.txt

    LIMIT_KEYS = ("min_interval_seconds", "max_per_hour", "max_per_run")


def api_limits(profile: Any, adapter_settings: Mapping[str, Any]) -> ApiLimits:
    """The limits for one run, from the run's ``[adapter]`` table.

    ``max_per_hour`` becomes a spacing of 3600 / max_per_hour seconds, when ``max_per_run`` is unset or larger than it and that is slower than
    ``min_interval_seconds``. Without any setting the profile's ``[access] min_interval_seconds`` applies.
    """
    api = profile.adapter_section.get("api", {}) or {}
    stated = {k: v for k, v in adapter_settings.items() if k in ApiLimits.LIMIT_KEYS}
    interval = float(stated.get("min_interval_seconds", profile.access.min_interval_seconds))
    per_hour = stated.get("max_per_hour")
    per_run = stated.get("max_per_run")
    within_hour = isinstance(per_run, int) and isinstance(per_hour, int) and 0 < per_run <= per_hour
    if isinstance(per_hour, int) and per_hour > 0 and not within_hour:
        interval = max(interval, 3600.0 / per_hour)   # a run that may pass the hourly limit is spread over it
    return ApiLimits(min_interval_seconds=interval,
                     max_per_run=per_run if isinstance(per_run, int) and per_run > 0 else None,
                     api_terms=api.get("access_rule") == "api_terms")


def check_api_limits(table: Any, where: str) -> list[str]:
    """Problems with an ``[api.limits]`` table or the same keys in ``[adapter]``."""
    if not isinstance(table, Mapping):
        return [f"{where}: must be a table"]
    problems = []
    for key in ApiLimits.LIMIT_KEYS:
        if key not in table:
            continue
        value = table[key]
        if key == "min_interval_seconds":
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                problems.append(f"{where}.{key}: must be a number of seconds, 0 or more")
        elif not isinstance(value, int) or isinstance(value, bool) or value < 1:
            problems.append(f"{where}.{key}: must be a whole number of 1 or more")
    return problems


@dataclass(frozen=True)
class DocumentType:
    """One type of document an adapter writes."""

    name: str          # "story", "video", "paper", "preprint", "primary"
    counted: bool      # counted in coverage figures (primary documents are not)
    description: str


@dataclass(frozen=True)
class Nouns:
    """Singular and plural nouns the report uses for documents and sources."""

    document: tuple[str, str]   # ("story", "stories"); ("paper", "papers")
    source: tuple[str, str]     # ("outlet", "outlets"); ("author", "authors")


@dataclass(frozen=True)
class CitationContext:
    """What ``find_citations`` may use besides the document itself."""

    corpus_by_url: Mapping[str, str]           # canonical URL (kept documents and collapsed copies) -> document id
    corpus_by_external_id: Mapping[str, str]   # "doi:10.1/x", "openalex:W123" -> document id
    profiles: Mapping[str, SourceProfile]
    cited_sources: Sequence[CitedSourceName]
    primary: PrimarySettings
    matcher: SourceNameMatcher                 # built by the core from profiles and cited_sources


@dataclass(frozen=True)
class CitedDocument:
    """A cited document that is not collected: a primary document or a referenced paper."""

    canonical_url: str
    external_ids: tuple[str, ...]
    type: str                          # "primary" or an adapter document type
    status: Literal["reference"]       # metadata only, outside the corpus
    source_hint: str | None            # how to name its source (host, author id)


@dataclass(frozen=True)
class CitationDetail:
    """What one reference citation is for, from an adapter's ``citation_details`` hook.

    ``purpose`` holds sorted, unique labels (``background``, ``methodology``, ``result``); ``contexts`` holds
    short quoted passages of the citing document around the citation, kept as data only.
    """

    from_id: str
    to_id: str
    purpose: tuple[str, ...]
    influential: bool
    contexts: tuple[str, ...]


@dataclass(frozen=True)
class Unreadable:
    """A candidate, seed or page that could not be read.

    ``reason`` is a fetch outcome other than ``"ok"`` (``robots``, ``paywall``,
    ``http_error``, ...) or ``"empty_text"``. ``fetch_result`` is the result of
    the direct read that failed; it is ``None`` when no request was sent
    (``robots``) or the failure came after a successful fetch (``empty_text``).
    ``archive_missed`` is true when an archive lookup was eligible and gave no
    usable capture.
    """

    candidate: Candidate | None        # None when returned before a candidate is attached
    reason: str
    fetch_result: FetchResult | None = None
    archive_missed: bool = False


class SourceAdapter(Protocol):
    """The interface every adapter implements. See the module docstring."""

    domain: Domain
    document_types: tuple[DocumentType, ...]   # must include "primary"
    analyses: frozenset[str]                   # names from the analysis registry this adapter allows
    citation_kinds: frozenset[str]             # subset of CITATION_KINDS the adapter writes
    nouns: Nouns

    def check_profile(self, raw: Mapping[str, Any], path: Path) -> list[str]:
        """Problems with the adapter-specific part of a profile, as ``"field: message"``; empty when valid."""
        ...

    def check_settings(self, raw: Mapping[str, Any]) -> list[str]:
        """Problems with run.toml's ``[adapter]`` table; empty when valid."""
        ...

    def discover(self, profile: SourceProfile, window: Window, subject: Subject,
                 settings: CollectSettings, relevance: RelevanceSettings,
                 adapter_settings: Mapping[str, Any], fetcher: Fetcher,
                 known: KnownDocuments) -> DiscoveryResult:
        """Candidates for one profile and window, using the source's own listings or index only.

        ``known`` lets update skip candidates already in the graph.
        """
        ...

    def read(self, candidate: Candidate, profile: SourceProfile, window: Window,
             fetcher: Fetcher) -> ExtractedDocument | Unreadable:
        """Text, date, authors or outlet, type and metadata for one candidate."""
        ...

    def source_for(self, doc: ExtractedDocument, profile: SourceProfile) -> SourceRow:
        """The Source that published the document (the outlet for news; the author or lab for papers)."""
        ...

    def dedup_rules(self) -> Sequence[DedupRule]:
        """Adapter rules applied after the core's canonical-URL rule and before near-duplicate text."""
        ...

    def find_citations(self, doc: ExtractedDocument, ctx: CitationContext) -> list[Citation]:
        """Citations from this document: links and attribution phrases for news,
        reference lists for papers, links and quotes for posts."""
        ...

    def cited_documents(self, citations: Sequence[Citation], fetcher: Fetcher) -> list[CitedDocument]:
        """Metadata for cited documents that are not collected (may return an empty list)."""
        ...


# ---------------------------------------------------------------------------
# Registration checks
# ---------------------------------------------------------------------------

AnalysisDomains: TypeAlias = Mapping[str, frozenset[str] | None]   # analysis name -> its domains, None for every domain


def registered_analyses() -> dict[str, frozenset[str] | None]:
    """Analysis names and their domains from the analysis registry; empty when it is not installed."""
    if importlib.util.find_spec(ANALYSIS_REGISTRY_MODULE) is None:
        return {}
    module = importlib.import_module(ANALYSIS_REGISTRY_MODULE)
    return {spec.name: spec.domains for spec in getattr(module, "ANALYSES", ())}


def _is_word(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _noun_pair(value: Any) -> bool:
    return isinstance(value, tuple) and len(value) == 2 and all(_is_word(v) for v in value)


def _string_set(value: Any) -> bool:
    return isinstance(value, AbstractSet) and all(isinstance(v, str) for v in value)


def check_adapter(adapter: Any, *, analyses: AnalysisDomains | None = None) -> list[str]:
    """Registration checks for one adapter; an empty list means it may be registered.

    Each problem is ``"<check>: <message>"``. The checks are:

    - ``domain``, ``document_types``, ``analyses``, ``citation_kinds``, ``nouns``:
      the five attributes are present and well formed;
    - ``operations``: the eight operations are present and callable;
    - ``primary_type``: the document types include one named ``primary``;
    - ``known_analyses``: every allowed analysis exists in the analysis registry;
    - ``analysis_domains``: every allowed analysis applies to the adapter's
      domain or to every domain;
    - ``known_citation_kinds``: every declared citation kind is one the graph
      stores on ``CITES`` relationships.

    ``analyses`` maps analysis names to their domains (``None`` for every
    domain); by default it is read from the analysis registry.
    """
    known = registered_analyses() if analyses is None else analyses
    problems: list[str] = []

    domain = getattr(adapter, "domain", None)
    if not _is_word(domain):
        problems.append("domain: the adapter must declare a non-empty domain name")
        domain = None

    types = getattr(adapter, "document_types", None)
    if not isinstance(types, tuple) or not all(
            isinstance(t, DocumentType) and _is_word(t.name) and isinstance(t.counted, bool)
            and isinstance(t.description, str) for t in types):
        problems.append("document_types: must be a tuple of DocumentType values, each with a name, "
                        "a counted flag and a description")
    else:
        names = [t.name for t in types]
        repeated = sorted({n for n in names if names.count(n) > 1})
        if repeated:
            problems.append(f"document_types: type names must be unique; repeated: {', '.join(repeated)}")
        if PRIMARY_TYPE not in names:
            problems.append("primary_type: the document types must include a type named 'primary'")

    allowed = getattr(adapter, "analyses", None)
    if not _string_set(allowed):
        problems.append("analyses: must be a set of analysis names")
    else:
        unknown = sorted(a for a in allowed if a not in known)
        if unknown:
            problems.append(f"known_analyses: not in the analysis registry: {', '.join(unknown)}")
        if domain is not None:
            outside = sorted(a for a in allowed if a in known and known[a] is not None and domain not in known[a])
            if outside:
                problems.append(f"analysis_domains: do not apply to domain {domain!r}: {', '.join(outside)}")

    kinds = getattr(adapter, "citation_kinds", None)
    if not _string_set(kinds):
        problems.append("citation_kinds: must be a set of CITES kinds")
    else:
        unknown_kinds = sorted(k for k in kinds if k not in CITATION_KINDS)
        if unknown_kinds:
            problems.append(f"known_citation_kinds: not kinds the graph stores on CITES "
                            f"({', '.join(sorted(CITATION_KINDS))}): {', '.join(unknown_kinds)}")

    nouns = getattr(adapter, "nouns", None)
    if not isinstance(nouns, Nouns) or not (_noun_pair(nouns.document) and _noun_pair(nouns.source)):
        problems.append("nouns: must be a Nouns value with (singular, plural) pairs for documents and sources")

    missing = [op for op in OPERATIONS if not callable(getattr(adapter, op, None))]
    if missing:
        problems.append(f"operations: missing or not callable: {', '.join(missing)}")

    return problems


class UnknownAdapter(UsageError, KeyError):
    """No adapter is registered under the requested name. Ends the CLI with USAGE.

    Also a ``KeyError``, so callers that treat a missing name as a lookup miss
    can catch it as one.
    """

    default_code = "usage.adapter"

    def __init__(self, name: str, registered: Sequence[str]) -> None:
        listed = ", ".join(registered) if registered else "none"
        super().__init__(f"no adapter named {name!r} is registered; registered adapters: {listed}",
                         field="adapter")
        self.name = name
        self.registered = tuple(registered)

    def __str__(self) -> str:
        return self.message


AdapterFactory = Callable[[], SourceAdapter]


def adapter_summary(name: str, adapter: SourceAdapter) -> dict[str, Any]:
    """The fields ``tracehound adapters`` shows for one adapter."""
    return {
        "name": name,
        "domain": adapter.domain,
        "document_types": [t.name for t in adapter.document_types],
        "citation_kinds": sorted(adapter.citation_kinds),
        "analyses": sorted(adapter.analyses),
        "nouns": {"document": list(adapter.nouns.document), "source": list(adapter.nouns.source)},
    }


# ---------------------------------------------------------------------------
# The registry, filled only from the ``tracehound.adapters`` entry-point group
# ---------------------------------------------------------------------------

ENTRY_POINT_GROUP = "tracehound.adapters"


@dataclass(frozen=True)
class RejectedAdapter:
    """An entry point whose adapter was left out of the registry, with every reason."""

    name: str
    value: str                    # the entry point's value, e.g. "tracehound_blogs.adapter:BlogsAdapter"
    problems: tuple[str, ...]     # "<check>: <message>"

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "value": self.value, "problems": list(self.problems)}


@dataclass
class AdapterRegistry:
    """Registered adapters by name, and the adapters left out with their reasons."""

    adapters: dict[str, SourceAdapter] = field(default_factory=dict)
    rejected: dict[str, RejectedAdapter] = field(default_factory=dict)

    def names(self) -> list[str]:
        return sorted(self.adapters)

    def get(self, name: str) -> SourceAdapter:
        try:
            return self.adapters[name]
        except KeyError:
            raise UnknownAdapter(name, self.names()) from None


def _entry_points() -> list[importlib.metadata.EntryPoint]:
    return list(importlib.metadata.entry_points(group=ENTRY_POINT_GROUP))


def _load(entry_point: importlib.metadata.EntryPoint) -> tuple[Any, list[str]]:
    try:
        factory = entry_point.load()
    except Exception as exc:  # an adapter that fails to import is left out, never fatal
        return None, [f"load: cannot import {entry_point.value!r}: {type(exc).__name__}: {exc}"]
    if not callable(factory):
        return None, [f"load: {entry_point.value!r} is not a callable that returns an adapter"]
    try:
        return factory(), []
    except Exception as exc:
        return None, [f"load: {entry_point.value!r} raised {type(exc).__name__}: {exc}"]


def load_registry(entry_points: Iterable[importlib.metadata.EntryPoint] | None = None, *,
                  analyses: AnalysisDomains | None = None) -> AdapterRegistry:
    """Build a registry from entry points (default: the ``tracehound.adapters`` group).

    Each adapter goes through ``check_adapter``; those that pass are kept and
    those that fail are recorded as rejected with every failed check.
    ``analyses`` maps analysis names to their domains for ``check_adapter``;
    by default it is read from the analysis registry.
    """
    points = _entry_points() if entry_points is None else list(entry_points)
    by_name: dict[str, list[importlib.metadata.EntryPoint]] = {}
    for point in points:
        by_name.setdefault(point.name, []).append(point)

    registry = AdapterRegistry()
    for name in sorted(by_name):
        group = by_name[name]
        if len(group) > 1:
            values = ", ".join(repr(p.value) for p in group)
            registry.rejected[name] = RejectedAdapter(
                name, group[0].value, (f"name: {name!r} is registered by more than one entry point: {values}",))
            continue
        point = group[0]
        adapter, problems = _load(point)
        if not problems:
            problems = check_adapter(adapter, analyses=analyses)
        if problems:
            registry.rejected[name] = RejectedAdapter(name, point.value, tuple(problems))
        else:
            registry.adapters[name] = adapter
    return registry


_current: AdapterRegistry | None = None


def current_registry() -> AdapterRegistry:
    """The registry for this process, loaded from the entry-point group on first use."""
    global _current
    if _current is None:
        _current = load_registry()
    return _current


def reset_registry() -> None:
    """Forget the loaded registry, so the next lookup reads the entry points again."""
    global _current
    _current = None


def __getattr__(name: str) -> Any:
    """``REJECTED``: adapters left out of this process's registry, name -> every failed check."""
    if name == "REJECTED":
        rejected = current_registry().rejected
        return {key: list(rejected[key].problems) for key in sorted(rejected)}
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def get_adapter(name: str) -> SourceAdapter:
    """The registered adapter named ``name``.

    Raises ``UnknownAdapter`` (a ``KeyError`` and a ``UsageError``) naming the
    registered adapters when there is none by that name.
    """
    return current_registry().get(name)


def adapter_names() -> list[str]:
    """The names of the registered adapters, sorted."""
    return current_registry().names()


# ---------------------------------------------------------------------------
# The `adapters` subcommand
# ---------------------------------------------------------------------------


def _line(row: dict[str, Any]) -> str:
    def listed(values: list[str]) -> str:
        return ", ".join(values) if values else "-"

    return (f"{row['name']}\tdomain: {row['domain']}\tdocument types: {listed(row['document_types'])}"
            f"\tcitation kinds: {listed(row['citation_kinds'])}\tanalyses: {listed(row['analyses'])}")


def adapters_command(args: argparse.Namespace, ctx: Context) -> CommandResult:  # noqa: ARG001
    """Handler of the ``adapters`` subcommand: every registered adapter sorted by name with its
    domain, document types, citation kinds and analyses, and the rejected adapters with their failed checks."""
    registry = current_registry()
    rows = [adapter_summary(name, registry.adapters[name]) for name in registry.names()]
    rejected = [registry.rejected[name] for name in sorted(registry.rejected)]
    warnings = [f"adapter {r.name!r} ({r.value}) is left out: {'; '.join(r.problems)}" for r in rejected]
    text = "\n".join(_line(row) for row in rows) if rows else "no adapters are registered"
    return CommandResult(result={"adapters": rows, "rejected": [r.as_dict() for r in rejected]},
                         warnings=warnings, text=text)


def _configure_adapters(parser: argparse.ArgumentParser) -> None:  # noqa: ARG001
    """The subcommand takes no arguments beyond the global options."""


register(Command(name="adapters",
                 help="list registered adapters with their domain, document types, citation kinds and analyses",
                 configure=_configure_adapters, handler=adapters_command))


__all__ = [
    "ANALYSIS_REGISTRY_MODULE", "CITATION_KINDS", "ENTRY_POINT_GROUP", "OPERATIONS", "PRIMARY_TYPE",
    "AdapterFactory", "AdapterRegistry", "CitationContext", "CitationDetail", "CitedDocument", "DocumentType", "Domain", "Nouns",
    "RejectedAdapter", "SourceAdapter", "UnknownAdapter", "Unreadable", "adapter_names", "adapter_summary",
    "adapters_command", "check_adapter", "current_registry", "get_adapter", "load_registry",
    "registered_analyses", "reset_registry",
]
