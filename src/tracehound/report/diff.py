"""``tracehound diff``: what changed between two generations of a run (Algorithm A11, Requirements 33.1-33.11).

The current graph and a snapshot (by default the previous generation's) are
opened read-only and the same saved queries run on both: ``diff_documents``,
``diff_sources``, ``claim_reach`` and ``first_reporter``. Rows are matched by
key; every figure in the result is a value from one of those rows. Lists are
sorted by key, so the same pair of graphs always gives the same JSON, which is
also written to ``diff/g<from>-g<to>.json``. The wording lists what was found
and how figures moved; it never calls a change growth or decline of anyone.
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import UsageError
from tracehound.graph.interface import open_store
from tracehound.runs import check_run_name, current_generation, graph_path, read_manifest, snapshot_path

DIFF_DIR = "diff"
ALL_ROWS = 1_000_000_000


@dataclass(frozen=True)
class ClaimChange:
    key: str
    label: str
    reach_before: int | None
    reach_after: int
    first_before: tuple[str, ...]
    first_after: tuple[str, ...]


@dataclass
class DiffResult:
    from_generation: int
    to_generation: int
    new_documents: list[dict] = field(default_factory=list)
    removed_documents: list[dict] = field(default_factory=list)
    new_claims: list[dict] = field(default_factory=list)
    new_sources: list[dict] = field(default_factory=list)
    reach_changed: list[ClaimChange] = field(default_factory=list)
    first_reporter_changed: list[ClaimChange] = field(default_factory=list)
    changed: bool = False

    LISTS = ("new_documents", "removed_documents", "new_claims", "new_sources", "reach_changed",
             "first_reporter_changed")

    def as_dict(self, limit: int | None = None) -> dict[str, Any]:
        data = asdict(self)
        data["counts"] = {name: len(data[name]) for name in self.LISTS}
        if limit is not None:
            for name in self.LISTS:
                data[name] = data[name][:limit]
        return data


def _keyed(rows: list[dict], key: str) -> dict[str, dict]:
    return {str(r[key]): r for r in rows}


def _first_ids(row: dict | None) -> tuple[str, ...]:
    return tuple(sorted(str(item["id"]) for item in (row or {}).get("first") or []))


def _read(store: Any) -> dict[str, dict[str, dict]]:
    return {"docs": _keyed(store.read("diff_documents"), "id"),
            "sources": _keyed(store.read("diff_sources"), "key"),
            "reach": _keyed(store.read("claim_reach", {"limit": ALL_ROWS}), "key"),
            "first": _keyed(store.read("first_reporter", {"limit": ALL_ROWS}), "key")}


def compare_graphs(now: dict[str, dict[str, dict]], then: dict[str, dict[str, dict]], from_generation: int,
                   to_generation: int) -> DiffResult:
    """The diff of two sets of keyed query rows (``_read`` output)."""

    def change(k: str) -> ClaimChange:
        before = then["reach"].get(k)
        return ClaimChange(key=k, label=str(now["reach"][k].get("label") or ""),
                           reach_before=int(before["documents"]) if before is not None else None,
                           reach_after=int(now["reach"][k]["documents"]),
                           first_before=_first_ids(then["first"].get(k)), first_after=_first_ids(now["first"].get(k)))

    reach_now, reach_then = now["reach"], then["reach"]
    shared = sorted(reach_now.keys() & reach_then.keys())
    result = DiffResult(
        from_generation=from_generation, to_generation=to_generation,
        new_documents=[now["docs"][k] for k in sorted(now["docs"].keys() - then["docs"].keys())],
        removed_documents=[then["docs"][k] for k in sorted(then["docs"].keys() - now["docs"].keys())],
        new_claims=[{"key": k, "label": reach_now[k].get("label"), "first_date": reach_now[k].get("first_date"),
                     "reach": int(reach_now[k]["documents"])} for k in sorted(reach_now.keys() - reach_then.keys())],
        new_sources=[now["sources"][k] for k in sorted(now["sources"].keys() - then["sources"].keys())],
        reach_changed=[change(k) for k in shared if reach_now[k]["documents"] != reach_then[k]["documents"]],
        first_reporter_changed=[change(k) for k in shared
                                if _first_ids(now["first"].get(k)) != _first_ids(then["first"].get(k))],
    )
    result.changed = any(getattr(result, name) for name in DiffResult.LISTS)
    return result


def diff(run_dir: Path, *, against: int | None = None, limit: int | None = None) -> tuple[DiffResult, Path]:
    """Compare the current graph with the snapshot of generation ``against`` (default: the previous one)."""
    run_dir = Path(run_dir)
    read_manifest(run_dir)
    if limit is not None and limit < 0:
        raise UsageError("--limit must be a whole number of at least 0", code="usage.arguments", field="limit")
    gen = current_generation(run_dir)
    base = against if against is not None else gen.number - 1
    if against is not None and not (1 <= against < gen.number):
        raise UsageError(f"--against must name an earlier generation, 1 to {gen.number - 1}",
                         code="usage.arguments", field="against")
    if base < 1 or not snapshot_path(run_dir, base).is_file():
        raise UsageError(f"run {run_dir.name!r} has no previous generation to compare with; run update first",
                         code="usage.generation", field="against")
    now_store = open_store(graph_path(run_dir), read_only=True)
    try:
        then_store = open_store(snapshot_path(run_dir, base), read_only=True)
        try:
            result = compare_graphs(_read(now_store), _read(then_store), base, gen.number)
        finally:
            then_store.close()
    finally:
        now_store.close()
    out = run_dir / DIFF_DIR / f"g{base:04d}-g{gen.number:04d}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(result.as_dict(limit), indent=2, sort_keys=True, ensure_ascii=False, default=str) + "\n",
                   encoding="utf-8", newline="\n")
    os.replace(tmp, out)
    return result, out


def _text(result: DiffResult, out: Path) -> str:
    if not result.changed:
        return f"no changes between generation {result.from_generation} and {result.to_generation}"
    lines = [f"changes between generation {result.from_generation} and {result.to_generation}:"]
    lines.append(f"  new documents: {len(result.new_documents)}")
    for d in result.new_documents:
        lines.append(f"    {d.get('date')} {d.get('source')}: {d.get('headline')}")
    lines.append(f"  documents no longer counted: {len(result.removed_documents)}")
    lines.append(f"  new claims: {len(result.new_claims)}")
    for c in result.new_claims:
        lines.append(f"    {c['label']} (carried by {c['reach']} documents, first on {c['first_date']})")
    lines.append(f"  new sources: {len(result.new_sources)}")
    for c in result.reach_changed:
        lines.append(f"  claim {c.label!r}: carried by {c.reach_before} then {c.reach_after} documents")
    for c in result.first_reporter_changed:
        lines.append(f"  claim {c.label!r}: earliest document changed from {', '.join(c.first_before) or 'none'} "
                     f"to {', '.join(c.first_after) or 'none'}")
    lines.append(f"written to {out.as_posix()}")
    return "\n".join(lines)


def _diff_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    result, out = diff(run_dir, against=args.against, limit=args.limit)
    data = result.as_dict(args.limit) | {"path": out.as_posix()}
    return CommandResult(result=data, run=run_dir.name, generation=result.to_generation, text=_text(result, out))


def _configure_diff(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--against", type=int, default=None, metavar="N",
                        help="compare with generation N (default: the previous generation)")
    parser.add_argument("--limit", type=int, default=None, metavar="N", help="list at most N items per list")


register(Command(name="diff", help="list what changed since the previous generation of a run",
                 configure=_configure_diff, handler=_diff_handler))

__all__ = ["ClaimChange", "DiffResult", "compare_graphs", "diff"]