"""Credit resolution and the ``resolve`` subcommand (Requirements 4.10, 24.1-24.9).

A credit (``credit`` or ``first_credit``) is a CITES relationship from a
document to the credited Source, with the indexes of the crediting sentences.
For each crediting sentence that carries a claim, the credit is resolved to
the earliest counted document of the credited source that carries the same
claim and is dated no later than the citing document (by ``published_at``,
else the date; a citing document known only by date counts as the end of
that day, a target known only by date as its start; ties go to the smaller
id). When a sentence carries several claims, the earliest target across them
wins. No model is used.

Resolved sentences move to a CITES relationship to that document with
resolution ``claim_date``, the credited source, the source credit's evidence
and ``later`` false; the source credit keeps the sentences left unresolved
and is removed when none remain. Both writes run in one transaction. Because
resolved sentences leave the source credit, running ``resolve`` again finds
nothing new and the graph stays the same.

After credit resolution the stage writes the ``[[statements]]`` entries as
Statement nodes and replaces their MENTIONS relationships, removing the
Statement nodes no longer configured
(``tracehound.analyse.statements``, Requirements 41.1-41.6); ``statements``
is recorded as ran only when at least one statement is configured.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.graph.interface import GraphStore

STAGE = "resolve"


@dataclass(frozen=True)
class ResolutionStats:
    """Credited sentences resolved to a document and still credited to a source only, over the whole graph."""

    resolved: int
    unresolved: int


def resolution_rows(candidates: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The ``resolve_credits`` and ``trim_source_credits`` rows for the ``credit_candidates`` rows."""
    # (from_id, source, kind) -> sentence index -> (to_ts, to_id) of the earliest target, or None.
    credits: dict[tuple[str, str, str], dict[int, tuple[str, str] | None]] = defaultdict(dict)
    for row in candidates:
        edge = (row["from_id"], row["source"], row["kind"])
        si = int(row["sentence_index"])
        best = credits[edge].get(si)
        if row.get("to_id") is not None:
            option = (str(row.get("to_ts") or ""), str(row["to_id"]))
            if best is None or option < best:
                best = option
        credits[edge][si] = best
    resolved: dict[tuple[str, str, str], dict[str, Any]] = {}
    trims: list[dict[str, Any]] = []
    for (from_id, source, kind), sentences in sorted(credits.items()):
        hits = {si: t for si, t in sentences.items() if t is not None}
        if not hits:
            continue
        for si, (_, to_id) in sorted(hits.items()):
            row = resolved.setdefault((from_id, to_id, kind), {"from_id": from_id, "to_id": to_id, "kind": kind,
                                                               "credited_source": source, "sentence_indexes": []})
            if si not in row["sentence_indexes"]:
                row["sentence_indexes"].append(si)
        trims.append({"from_id": from_id, "credited_source": source, "kind": kind,
                      "remaining": sorted(si for si in sentences if si not in hits)})
    rows = [resolved[k] for k in sorted(resolved)]
    for row in rows:
        row["sentence_indexes"].sort()
    return rows, trims


def resolve_credits(store: GraphStore, ids: Sequence[str] | None = None) -> ResolutionStats:
    """Resolve the credits of the counted documents in ``ids`` (all when ``None``) and record the counts.

    Writes ``credits_resolved`` and ``credits_unresolved`` on the latest Run node.
    """
    candidates = store.read("credit_candidates", {"ids": list(ids) if ids is not None else None})
    rows, trims = resolution_rows(candidates)
    if rows:
        with store.transaction():
            store.write("resolve_credits", rows)
            store.write("trim_source_credits", trims)
    counts = store.read("credit_counts")
    stats = ResolutionStats(int(counts[0]["resolved"] or 0) if counts else 0,
                            int(counts[0]["unresolved"] or 0) if counts else 0)
    runs = store.read("run_info")
    if runs:
        store.run("upsert_run", {"id": runs[0]["id"], "props": {"credits_resolved": stats.resolved,
                                                                "credits_unresolved": stats.unresolved}})
    return stats


def _resolve_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound resolve <run>`` (Requirements 4.10, 24.1-24.9)."""
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.config import load_run_config  # noqa: PLC0415
    from tracehound.runs import CONFIG_NAME, StageOutcome, check_run_name, read_manifest, run_stage  # noqa: PLC0415

    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    config = load_run_config(run_dir / CONFIG_NAME)
    adapter = get_adapter(config.adapter)

    def body(sctx: Any) -> Any:
        from tracehound.analyse.cite_stage import kept_documents  # noqa: PLC0415
        from tracehound.analyse.statements import write_statements  # noqa: PLC0415

        stats = resolve_credits(sctx.store)
        docs = (kept_documents(run_dir, {r["id"] for r in sctx.store.read("counted_documents")})
                if config.statements else [])
        n_statements, n_mentions = write_statements(sctx.store, docs, config.statements)
        ran = ["resolution", "statements"] if config.statements else ["resolution"]
        return StageOutcome(result={"credits_resolved": stats.resolved, "credits_unresolved": stats.unresolved,
                                    "statements": n_statements, "mentions": n_mentions}, ran=ran)

    outcome = run_stage(STAGE, run_dir, adapter, body)
    if outcome.text is None and "credits_resolved" in outcome.result:
        r = outcome.result
        outcome.text = (f"resolve: {r['credits_resolved']} credited sentences resolved to a document, "
                        f"{r['credits_unresolved']} left credited to a source")
    return outcome


def _configure_resolve(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")


register(Command(name="resolve", help="resolve source credits to the earliest document carrying the same claim",
                 configure=_configure_resolve, handler=_resolve_handler))


__all__ = ["ResolutionStats", "resolution_rows", "resolve_credits"]
