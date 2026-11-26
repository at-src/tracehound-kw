"""The adapter registry, filled only from the ``tracehound.adapters`` entry-point group.

Each entry point in the group names one adapter: the entry-point name is the
adapter name, and the value points to a callable that takes no arguments and
returns the adapter (usually the adapter class). tracehound's own adapters are
entries in the same group, registered in its ``pyproject.toml``; an adapter
from another installed package is registered the same way in that package's
``pyproject.toml``::

    [project.entry-points."tracehound.adapters"]
    blogs = "tracehound_blogs.adapter:BlogsAdapter"

Every loaded adapter goes through ``tracehound.adapters.base.check_adapter``.
An adapter that cannot be loaded, or fails any check, is left out of the
registry with each failed check reported by name; the other adapters are kept.
Two entry points with the same name are both left out, since neither can be
chosen over the other.

The ``adapters`` subcommand lists the registered adapters, sorted by name,
with their domain, document types, citation kinds and analyses, and reports
each adapter that was left out with its reasons.
"""

from __future__ import annotations

import argparse
import importlib.metadata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from tracehound.adapters.base import (
    AnalysisDomains,
    SourceAdapter,
    UnknownAdapter,
    adapter_summary,
    check_adapter,
)
from tracehound.cli import Command, CommandResult, Context, register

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


def get_adapter(name: str) -> SourceAdapter:
    """The registered adapter named ``name``; raises ``UnknownAdapter`` (a ``KeyError``) otherwise."""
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


def _handler(args: argparse.Namespace, ctx: Context) -> CommandResult:  # noqa: ARG001
    registry = current_registry()
    rows = [adapter_summary(name, registry.adapters[name]) for name in registry.names()]
    rejected = [registry.rejected[name] for name in sorted(registry.rejected)]
    warnings = [f"adapter {r.name!r} ({r.value}) is left out: {'; '.join(r.problems)}" for r in rejected]
    text = "\n".join(_line(row) for row in rows) if rows else "no adapters are registered"
    return CommandResult(result={"adapters": rows, "rejected": [r.as_dict() for r in rejected]},
                         warnings=warnings, text=text)


def _configure(parser: argparse.ArgumentParser) -> None:  # noqa: ARG001
    """The subcommand takes no arguments beyond the global options."""


register(Command(name="adapters",
                 help="list registered adapters with their domain, document types, citation kinds and analyses",
                 configure=_configure, handler=_handler))
