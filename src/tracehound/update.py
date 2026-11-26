"""``tracehound update``: extend a finished run with a new generation (Algorithm A10, Requirements 8.6, 9.8,
11.4, 22.8, 23.6, 32.1-32.13).

A finished generation is snapshotted into ``snapshots/g<NNNN>/`` and a new
``Run`` node is written (``runs.begin_generation``); then every stage from
``collect`` to ``report`` runs in the new generation. The stages are
incremental by themselves in a later generation: ``collect`` reads only
documents not yet in the graph plus transient-failure retries, ``claims``
extends the saved groups, ``tone`` rates only unrated documents, and ``cite``,
``resolve``, ``language``, ``rank``, ``export`` and ``report`` recompute over
the whole graph, which keeps the result equal to a full run over the same
documents. A generation that stops for model answers (exit 3) is continued by
the next ``update`` instead of starting another one.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
from pathlib import Path
from typing import Any

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import ExitCode, UsageError
from tracehound.runs import (CONFIG_NAME, _run_handler, begin_generation, check_run_name, current_generation,
                             finish_generation, graph_path, read_manifest)


def _end_date(value: str | None) -> datetime.date | None:
    if value is None:
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        raise UsageError(f"--end {value!r} is not a date in the form YYYY-MM-DD", code="usage.arguments",
                         field="end") from None


def update(run_dir: Path, ctx: Context, args: argparse.Namespace) -> CommandResult:
    """Start or continue a generation and run the pipeline in it; see the module docstring."""
    from tracehound.config import load_run_config, write_run_config  # noqa: PLC0415
    from tracehound.graph.interface import open_store  # noqa: PLC0415

    run_dir = Path(run_dir)
    read_manifest(run_dir)
    end = _end_date(args.end)
    gen = current_generation(run_dir)
    continued = not gen.finished
    snapshot = None
    if continued:
        if end is not None:
            raise UsageError(f"generation {gen.number} has not finished; --end applies only when a new "
                             "generation starts", code="usage.generation", field="end")
    else:
        config = load_run_config(run_dir / CONFIG_NAME)
        if end is not None:
            if end < config.window.end:
                raise UsageError(f"--end {end.isoformat()} is earlier than window.end "
                                 f"{config.window.end.isoformat()}; update never shortens the window",
                                 code="usage.window", field="end")
        open_store(graph_path(run_dir), read_only=True).close()   # LOCKED before anything is written
        if end is not None and end > config.window.end:
            config = dataclasses.replace(config, window=dataclasses.replace(config.window, end=end))
            write_run_config(config, run_dir / CONFIG_NAME)
        gen = begin_generation(run_dir, config, graph_path(run_dir))
        snapshot = gen.snapshot

    stage_args = argparse.Namespace(run=run_dir.name, offline=args.offline, seed=[], link_list=None,
                                    archive_fallback=args.archive_fallback,
                                    approve_model_calls=args.approve_model_calls, source=list(args.source))
    outcome = _run_handler(stage_args, ctx)
    stages = outcome.result.get("stages", [])
    new_documents = _new_documents(run_dir, gen.number)
    if outcome.exit_code in (ExitCode.OK, ExitCode.PARTIAL) and outcome.result.get("stopped_at") is None:
        store = open_store(graph_path(run_dir))
        try:
            store.run("upsert_run", {"id": gen.run_id, "props": {"new_documents": new_documents}})
        finally:
            store.close()
        finish_generation(run_dir, gen)
    result: dict[str, Any] = {"generation": gen.number, "continued": continued, "new_documents": new_documents,
                              "snapshot": snapshot.as_posix() if snapshot is not None else None,
                              "stages": stages, "stopped_at": outcome.result.get("stopped_at"),
                              "not_run": outcome.result.get("not_run", [])}
    lines = [f"update {run_dir.name}: generation {gen.number}" + (" (continued)" if continued else "")
             + f", {new_documents} new documents"]
    if outcome.text:
        lines.append(outcome.text)
    return CommandResult(result=result, exit_code=outcome.exit_code, run=run_dir.name, generation=gen.number,
                         warnings=outcome.warnings, errors=outcome.errors, text="\n".join(lines))


def _new_documents(run_dir: Path, number: int) -> int:
    """Documents the generation's collect added, as recorded on its Run node."""
    from tracehound.graph.interface import open_store  # noqa: PLC0415
    from tracehound.runs import run_id  # noqa: PLC0415

    store = open_store(graph_path(run_dir), read_only=True)
    try:
        rows = store.read("run_info")
    finally:
        store.close()
    row = rows[0] if rows else {}
    if row.get("id") != run_id(run_dir.name, number):
        return 0
    return int(row.get("new_documents") or 0)


def _update_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    return update(Path(ctx.runs_dir) / check_run_name(args.run), ctx, args)


def _configure_update(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--end", default=None, metavar="DATE",
                        help="extend window.end to this date, YYYY-MM-DD (never earlier than the current end)")
    parser.add_argument("--offline", action="store_true", default=False,
                        help="collect reads only from the run's cache; nothing is requested")
    parser.add_argument("--source", action="append", default=[], metavar="KEY",
                        help="collect only this included source (repeatable)")
    parser.add_argument("--archive-fallback", action="store_true", default=False,
                        help="collect reads failed, robots-allowed pages from the Internet Archive (off by default)")
    parser.add_argument("--approve-model-calls", action="store_true", default=False,
                        help="approve the planned model calls of claims and tone")


register(Command(name="update", help="add a new generation: collect what is new and rerun later stages for it",
                 configure=_configure_update, handler=_update_handler))

__all__ = ["update"]