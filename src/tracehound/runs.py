"""Run folder state: ``manifest.json`` and the shared stage runner.

``manifest.json`` holds the operational state of a run per generation: the
status of each stage, its exit code and timings. The graph stays the single
source of truth for the run's data; the manifest records how stages ended.

Shape::

    {
      "run": "demo",
      "generations": {
        "1": {"stages": {"collect": {"status": "ok", "exit_code": 0,
                                     "started_at": "...", "finished_at": "..."},
                         "tone": {"status": "skipped", "exit_code": 0, "reason": "...", ...}}}
      }
    }

Every stage subcommand runs through ``run_stage``. It refuses a stage whose
prerequisite stages have not finished (USAGE), skips a stage whose analyses do
not apply to the run's adapter (OK, ``"skipped": true``), runs the stage body
otherwise, and keeps ``analyses_ran`` and ``analyses_skipped`` on the latest
``Run`` node in step with the outcome.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tracehound.analyse.registry import AnalysisSpec, analyses_for_stage, skip_reason
from tracehound.errors import ExitCode, UsageError, exit_code_for
from tracehound.graph.interface import GraphStore, open_store

if TYPE_CHECKING:
    from tracehound.adapters.base import SourceAdapter
    from tracehound.cli import CommandResult

MANIFEST_NAME = "manifest.json"
GRAPH_SUFFIX = ".rl"

# The stages each stage needs finished first, taken from what each stage reads
# (design, "Pipeline stages"). Checked transitively.
PREREQUISITES: dict[str, tuple[str, ...]] = {
    "init": (),
    "collect": ("init",),
    "cite": ("collect",),
    "claims": ("collect",),
    "resolve": ("cite", "claims"),
    "tone": ("collect",),
    "language": ("claims",),
    "rank": ("cite",),
    "export": ("rank",),
    "report": ("export",),
}
STAGES: tuple[str, ...] = tuple(PREREQUISITES)

# Statuses that count as finished for a later stage.
FINISHED = frozenset({"ok", "partial", "skipped"})

# Exit codes recorded in manifest.json and the status each is recorded as.
# USAGE, LOCKED and NOT_APPROVED leave the run folder unchanged.
RECORDED_STATUS: dict[ExitCode, str] = {
    ExitCode.OK: "ok",
    ExitCode.PARTIAL: "partial",
    ExitCode.AWAITING_MODEL: "awaiting_model",
    ExitCode.ERROR: "error",
}


# ---------------------------------------------------------------------------
# manifest.json
# ---------------------------------------------------------------------------


def manifest_path(run_dir: Path) -> Path:
    return Path(run_dir) / MANIFEST_NAME


def graph_path(run_dir: Path) -> Path:
    """The run's graph file, ``runs/<run>/<run>.rl``."""
    run_dir = Path(run_dir)
    return run_dir / f"{run_dir.name}{GRAPH_SUFFIX}"


def new_manifest(run: str) -> dict[str, Any]:
    return {"run": run, "generations": {}}


def read_manifest(run_dir: Path) -> dict[str, Any]:
    """Read ``manifest.json``; raises ``UsageError`` when the run folder or the manifest is missing or invalid."""
    run_dir = Path(run_dir)
    path = manifest_path(run_dir)
    if not run_dir.is_dir():
        raise UsageError(f"run {run_dir.name!r} does not exist in {str(run_dir.parent)!r}; run init first",
                         code="usage.run", field="run")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise UsageError(f"run {run_dir.name!r} has no {MANIFEST_NAME}; run init first",
                         code="usage.run", field="run") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UsageError(f"{MANIFEST_NAME} of run {run_dir.name!r} cannot be read: {exc}",
                         code="usage.manifest") from None
    if not isinstance(data, dict) or not isinstance(data.get("generations"), dict):
        raise UsageError(f"{MANIFEST_NAME} of run {run_dir.name!r} has no generations table",
                         code="usage.manifest")
    return data


def write_manifest(run_dir: Path, manifest: Mapping[str, Any]) -> None:
    """Write ``manifest.json`` whole, through a temporary file replaced in one step."""
    path = manifest_path(run_dir)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def generation_entry(manifest: dict[str, Any], generation: int) -> dict[str, Any]:
    """The manifest entry for ``generation``, created empty when absent."""
    entry = manifest["generations"].setdefault(str(generation), {})
    entry.setdefault("stages", {})
    return entry


def stage_status(manifest: Mapping[str, Any], generation: int, stage: str) -> str | None:
    """The recorded status of ``stage`` in ``generation``, or ``None`` when it has not run."""
    entry = manifest.get("generations", {}).get(str(generation), {})
    record = entry.get("stages", {}).get(stage)
    return record.get("status") if isinstance(record, dict) else None


def record_stage(manifest: dict[str, Any], generation: int, stage: str, *, status: str, exit_code: int,
                 started_at: str, finished_at: str, reason: str | None = None,
                 analyses: list[str] | None = None, skipped_analyses: Mapping[str, str] | None = None) -> None:
    """Set the record of ``stage`` in ``generation``, replacing any earlier record of the same stage."""
    record: dict[str, Any] = {"status": status, "exit_code": int(exit_code),
                              "started_at": started_at, "finished_at": finished_at}
    if reason is not None:
        record["reason"] = reason
    if analyses is not None:
        record["analyses"] = list(analyses)
    if skipped_analyses:
        record["skipped_analyses"] = dict(skipped_analyses)
    generation_entry(manifest, generation)["stages"][stage] = record


def _init_finished(manifest: Mapping[str, Any]) -> bool:
    # init runs once per run, in generation 1; later generations are started by update.
    return any(stage_status(manifest, int(g), "init") in FINISHED for g in manifest.get("generations", {}))


def missing_prerequisite(manifest: Mapping[str, Any], generation: int, stage: str) -> str | None:
    """The first prerequisite of ``stage`` (transitively, nearest first) not finished in ``generation``."""
    seen: set[str] = set()
    queue = list(PREREQUISITES[stage])
    while queue:
        need = queue.pop(0)
        if need in seen:
            continue
        seen.add(need)
        done = _init_finished(manifest) if need == "init" else stage_status(manifest, generation, need) in FINISHED
        if not done:
            return need
        queue.extend(PREREQUISITES[need])
    return None


# ---------------------------------------------------------------------------
# The stage runner
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StageContext:
    """What a stage body receives."""

    stage: str
    run: str
    run_dir: Path
    generation: int
    run_id: str
    store: GraphStore
    adapter: SourceAdapter
    analyses: tuple[AnalysisSpec, ...]   # the stage's analyses that apply to the adapter


@dataclass
class StageOutcome:
    """What a stage body returns. A body that fails raises an exception from ``tracehound.errors``."""

    result: dict[str, Any] = field(default_factory=dict)
    exit_code: ExitCode = ExitCode.OK
    warnings: list[str] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)


StageBody = Callable[[StageContext], StageOutcome]
Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _latest_run(store: GraphStore, run: str) -> dict[str, Any]:
    rows = store.read("run_info")
    if not rows:
        raise UsageError(f"run {run!r} has no Run node; run init first", code="usage.run", field="run")
    return rows[0]


def _skipped_map(text: Any) -> dict[str, str]:
    if not text:
        return {}
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return {}
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}


def _record_skips(store: GraphStore, run_node: Mapping[str, Any], skipped: Mapping[str, str]) -> None:
    merged = _skipped_map(run_node.get("analyses_skipped")) | dict(skipped)
    store.run("upsert_run", {"id": run_node["id"],
                             "props": {"analyses_skipped": json.dumps(merged, sort_keys=True)}})


def _record_ran(store: GraphStore, run_node: Mapping[str, Any], names: list[str]) -> list[str]:
    ran = list(run_node.get("analyses_ran") or [])
    for name in names:
        if name not in ran:
            ran.append(name)
    store.run("upsert_run", {"id": run_node["id"], "props": {"analyses_ran": ran}})
    return ran


def run_stage(stage: str, run_dir: Path, adapter: SourceAdapter, body: StageBody, *,
              clock: Clock = _utc_now) -> CommandResult:
    """Run one stage of the run in ``run_dir`` with the shared checks and records.

    1. A stage whose prerequisite stage has not finished in the current
       generation is refused with USAGE naming the missing stage; the graph and
       the run folder are left unchanged (Requirement 1.7).
    2. A stage whose analyses all fail ``applies`` is skipped: the reason is
       recorded in ``manifest.json`` and in ``analyses_skipped`` on the latest
       ``Run`` node, the result carries ``"skipped": true`` and the reason, and
       the exit code is OK; nothing else in the graph changes (Requirements
       1.15, 6.2, 6.3, 6.6). Analyses of a running stage that do not apply are
       recorded as skipped the same way.
    3. Otherwise the body runs. When it ends with OK, the stage's applying
       analyses are added to ``analyses_ran``, each at most once (Requirement
       6.5); any other exit code leaves ``analyses_ran`` unchanged (Requirement
       6.7). OK, PARTIAL, AWAITING_MODEL and ERROR are recorded in
       ``manifest.json``; USAGE, LOCKED and NOT_APPROVED leave it unchanged.
    """
    from tracehound.cli import CommandResult  # noqa: PLC0415  (cli is the entry point; import on use)

    if stage not in PREREQUISITES:
        raise ValueError(f"unknown stage {stage!r}")
    run_dir = Path(run_dir)
    run = run_dir.name
    manifest = read_manifest(run_dir)
    started_at = _iso(clock())

    if not graph_path(run_dir).is_file():
        raise UsageError(f"run {run!r} has no graph file {graph_path(run_dir).name}; run init first",
                         code="usage.run", field="run")
    store = open_store(graph_path(run_dir))
    try:
        run_node = _latest_run(store, run)
        generation = int(run_node["generation"])
        missing = missing_prerequisite(manifest, generation, stage)
        if missing is not None:
            raise UsageError(f"stage {stage} needs stage {missing} to finish first in generation {generation}; "
                             f"run {missing} first", code="usage.stage_order", field=missing)

        declared = analyses_for_stage(stage)
        reasons = {spec.name: reason for spec in declared if (reason := skip_reason(spec, adapter)) is not None}
        running = tuple(spec for spec in declared if spec.name not in reasons)

        if declared and not running:
            reason = "; ".join(reasons[spec.name] for spec in declared)
            _record_skips(store, run_node, reasons)
            record_stage(manifest, generation, stage, status="skipped", exit_code=ExitCode.OK,
                         started_at=started_at, finished_at=_iso(clock()), reason=reason,
                         skipped_analyses=reasons)
            write_manifest(run_dir, manifest)
            return CommandResult(result={"stage": stage, "skipped": True, "reason": reason,
                                         "analyses": [spec.name for spec in declared]},
                                 run=run, generation=generation, text=f"{stage}: skipped: {reason}")

        ctx = StageContext(stage=stage, run=run, run_dir=run_dir, generation=generation, run_id=run_node["id"],
                           store=store, adapter=adapter, analyses=running)

        def finish(exit_code: ExitCode, analyses: list[str] | None) -> None:
            # Records only outcomes that may touch the run folder; skip records go with them.
            status = RECORDED_STATUS.get(exit_code)
            if status is None:
                return
            if reasons:
                _record_skips(store, run_node, reasons)
            record_stage(manifest, generation, stage, status=status, exit_code=exit_code,
                         started_at=started_at, finished_at=_iso(clock()), analyses=analyses,
                         skipped_analyses=reasons)
            write_manifest(run_dir, manifest)

        try:
            outcome = body(ctx)
        except Exception as exc:
            finish(exit_code_for(exc), None)
            raise

        exit_code = ExitCode(outcome.exit_code)
        names = [spec.name for spec in running]
        if exit_code == ExitCode.OK and names:
            _record_ran(store, run_node, names)
        finish(exit_code, names if exit_code == ExitCode.OK else None)
        result = {"stage": stage, "skipped": False} | dict(outcome.result)
        return CommandResult(result=result, exit_code=exit_code, run=run, generation=generation,
                             warnings=list(outcome.warnings), errors=list(outcome.errors))
    finally:
        store.close()


__all__ = [
    "FINISHED", "MANIFEST_NAME", "PREREQUISITES", "STAGES", "StageBody", "StageContext", "StageOutcome",
    "generation_entry", "graph_path", "manifest_path", "missing_prerequisite", "new_manifest",
    "read_manifest", "record_stage", "run_stage", "stage_status", "write_manifest",
]
