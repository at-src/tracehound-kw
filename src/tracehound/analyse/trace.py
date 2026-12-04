"""The ``trace`` subcommand: one document's upstream, downstream, reach and a shortest path (Requirements 1.10,
1.16, 12.5, 18.1-18.11, 46.7).

``tracehound trace <run> (--id ID | --url URL) [--to ID_OR_KEY] [--limit N]``
opens the run's graph read-only and reports, for one document:

- the document itself: id, headline, url, source and date;
- its upstream: every node it reaches along CITES within 6 hops, with the
  shortest depth, whether a path uses a later citation and whether the node
  is an end point (it cites nothing);
- its downstream: every counted document that reaches it along CITES within
  6 hops, with the shortest depth;
- its direct reach (counted documents citing it) and total reach (counted
  documents downstream of it);
- with ``--to``, a shortest CITES path to the document or source named, or
  "no path".

``--url`` is canonicalised with the profile that owns its host, if any, and
looked up by canonical URL or as a collapsed copy's URL (as given or
canonical), so seed URLs and copy URLs find their document. An unknown id or
URL exits USAGE naming it, and the graph is never written. A graph held by
another process exits LOCKED.

When the first argument is an http(s) URL, ``trace`` instead starts a news
trace from that link: see ``tracehound.seedtrace``.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import UsageError
from tracehound.graph.interface import GraphStore

DEFAULT_LIMIT = 200


def run_profiles(run_dir: Path) -> dict[str, Any]:
    """The profiles of the run's recorded profiles folder and its automatic profiles, or none when that folder
    cannot be read."""
    from tracehound.profiles import load_run_profiles  # noqa: PLC0415
    from tracehound.runs import run_sources_dir  # noqa: PLC0415

    try:
        return dict(load_run_profiles(run_sources_dir(run_dir), run_dir))
    except UsageError:
        return {}


def url_candidates(url: str, profiles: Mapping[str, Any]) -> list[str]:
    """The URLs to look up for ``url``: as given (trimmed), then canonicalised with its owning profile, if any."""
    from tracehound.collect.dedup import canonicalise_owned  # noqa: PLC0415

    given = url.strip()
    return list(dict.fromkeys([given, canonicalise_owned(given, profiles)]))


def find_document_by_url(store: GraphStore, url: str, profiles: Mapping[str, Any]) -> str | None:
    """The id of the document whose canonical URL or a copy URL equals ``url``, as given or canonical."""
    for candidate in url_candidates(url, profiles):
        rows = store.read("document_by_url", {"url": candidate})
        if rows:
            return str(rows[0]["id"])
    return None


def trace_document(store: GraphStore, doc: str, *, to: str | None = None,
                   limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """The trace result for document ``doc``; raises ``UsageError`` when the graph holds no such document."""
    summary = store.read("document_summary", {"id": doc})
    if not summary:
        raise UsageError(f"no document with id {doc!r} in the run's graph", code="usage.trace", field="id")
    reach = store.read("reach_of", {"id": doc})
    result: dict[str, Any] = {
        "document": summary[0],
        "upstream": store.read("upstream", {"id": doc, "limit": limit}),
        "downstream": store.read("downstream", {"id": doc, "limit": limit}),
        "direct_reach": int(reach[0]["direct"]) if reach else 0,
        "total_reach": int(reach[0]["total"]) if reach else 0,
    }
    if to is not None:
        rows = store.read("shortest_path", {"from": doc, "to": to})
        result["to"] = to
        result["path"] = rows[0] if rows else None
    return result


def _value(value: Any) -> str:
    return "-" if value is None or value == "" else str(value)


def trace_text(result: Mapping[str, Any]) -> str:
    """Plain-text sections for a trace result."""
    doc = result["document"]
    lines = [f"document {doc['id']}",
             f"  headline: {_value(doc.get('headline'))}",
             f"  source: {_value(doc.get('source'))}, date: {_value(doc.get('date'))}",
             f"  url: {_value(doc.get('url'))}",
             "",
             f"upstream: {len(result['upstream'])} nodes"]
    for row in result["upstream"]:
        marks = [m for m, on in (("end point", row.get("end_point")), ("via later citation", row.get("via_later")))
                 if on]
        extra = f" ({', '.join(marks)})" if marks else ""
        lines.append(f"  depth {row['depth']}: {row['label']} {row['node']}, source {_value(row.get('source'))}, "
                     f"date {_value(row.get('date'))}{extra}")
    lines += ["", f"downstream: {len(result['downstream'])} counted documents"]
    for row in result["downstream"]:
        lines.append(f"  depth {row['depth']}: {row['id']}, source {_value(row.get('source'))}, "
                     f"date {_value(row.get('date'))}, {_value(row.get('headline'))}")
    lines += ["", f"reach: direct {result['direct_reach']}, total {result['total_reach']}"]
    if "to" in result:
        path = result["path"]
        lines.append("")
        if path is None:
            lines.append(f"path to {result['to']}: no path within 6 hops")
        else:
            steps = [path["nodes"][0]]
            for kind, node in zip(path["kinds"], path["nodes"][1:], strict=False):
                steps.append(f"-[{kind}]-> {node}")
            lines.append(f"path to {result['to']}: {path['hops']} hops: " + " ".join(steps))
    return "\n".join(lines)


def _trace_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound trace <url>`` starts a news trace from one link (``tracehound.seedtrace``); ``tracehound trace
    <run>`` traces one document of an existing run (Requirements 1.10, 1.16, 11.1, 11.7, 12.5, 18.1-18.11, 46.7)."""
    from tracehound import seedtrace  # noqa: PLC0415

    if seedtrace.is_seed_url(args.run):
        return seedtrace.trace_url(args, ctx)
    return _trace_document_handler(args, ctx)


def _trace_document_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound trace <run> (--id ID | --url URL)``."""
    from tracehound.graph.interface import open_store  # noqa: PLC0415
    from tracehound.runs import check_run_name, graph_path, read_manifest  # noqa: PLC0415
    from tracehound.seedtrace import SEED_OPTIONS  # noqa: PLC0415

    for option, default in SEED_OPTIONS.items():
        if getattr(args, option, default) != default:
            flag = "--" + option.replace("_", "-")
            raise UsageError(f"tracehound trace: {flag} is for trace <url>, not for tracing a document in a run",
                             code="usage.arguments", field=option)
    if args.id is None and args.url is None:
        raise UsageError("tracehound trace: one of the arguments --id --url is required", code="usage.arguments")
    if args.id is not None and args.url is not None:
        raise UsageError("tracehound trace: argument --url: not allowed with argument --id", code="usage.arguments")
    if args.limit < 0:
        raise UsageError("--limit must be a whole number of at least 0", code="usage.arguments", field="limit")
    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    if not graph_path(run_dir).is_file():
        raise UsageError(f"run {run_dir.name!r} has no graph file {graph_path(run_dir).name}; run init first",
                         code="usage.run", field="run")
    profiles = run_profiles(run_dir) if args.url is not None else {}
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        doc = args.id
        if args.url is not None:
            doc = find_document_by_url(store, args.url, profiles)
            if doc is None:
                raise UsageError(f"no document with URL {args.url!r} in the run's graph", code="usage.trace",
                                 field="url")
        result = trace_document(store, doc, to=args.to, limit=args.limit)
        latest = store.read("run_info")
    finally:
        store.close()
    generation = int(latest[0]["generation"]) if latest else None
    return CommandResult(result=result, run=run_dir.name, generation=generation, text=trace_text(result))


def _configure_trace(parser: argparse.ArgumentParser) -> None:
    from tracehound.seedtrace import add_seed_options  # noqa: PLC0415

    parser.add_argument("run", metavar="RUN_OR_URL",
                        help="run name (trace a document in that run) or a story URL (start a news trace from it)")
    which = parser.add_argument_group("trace <run> (one document in an existing run; give --id or --url)")
    which.add_argument("--id", default=None, help="id of the document to trace")
    which.add_argument("--url", default=None, help="URL of the document to trace (canonical, copy or seed URL)")
    which.add_argument("--to", default=None, metavar="ID_OR_KEY",
                       help="also find a shortest citation path to this document id or source key")
    which.add_argument("--limit", type=int, default=DEFAULT_LIMIT, metavar="N",
                       help=f"list at most N upstream and N downstream rows (default {DEFAULT_LIMIT})")
    add_seed_options(parser)


register(Command(name="trace", help="start a news trace from a story URL, or show a document's upstream and "
                                    "downstream citations, its reach and a shortest path",
                 configure=_configure_trace, handler=_trace_handler))


__all__ = ["DEFAULT_LIMIT", "find_document_by_url", "run_profiles", "trace_document", "trace_text",
           "url_candidates"]
