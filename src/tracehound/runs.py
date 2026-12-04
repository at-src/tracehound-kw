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

This module also implements the run-folder subcommands ``init``, ``status``
and ``query``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tracehound.analyse.registry import ANALYSES, AnalysisSpec, analyses_for_stage, skip_reason
from tracehound.cli import Command, CommandResult, Context, register
from tracehound.config import DEFAULT_SOURCES_DIR, check_sources_dir
from tracehound.errors import ExitCode, StoreError, TracehoundError, UsageError, exit_code_for
from tracehound.graph.interface import GraphStore, check_params, list_queries, open_store

if TYPE_CHECKING:
    import argparse

    from tracehound.adapters.base import SourceAdapter
    from tracehound.config import RunConfig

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
    sources_dir: Path | None = None      # the run's recorded profiles folder, for stages that read profiles


@dataclass
class StageOutcome:
    """What a stage body returns. A body that fails raises an exception from ``tracehound.errors``."""

    result: dict[str, Any] = field(default_factory=dict)
    exit_code: ExitCode = ExitCode.OK
    warnings: list[str] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    # The analyses the body ran; ``None`` means every applying analysis of the stage. An analysis the
    # stage declares but whose body has not run it is not added to ``analyses_ran``.
    ran: list[str] | None = None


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


def _record_ran(store: GraphStore, run_node: Mapping[str, Any], names: list[str],
                replace: tuple[str, ...] = ()) -> list[str]:
    """Add ``names`` to ``analyses_ran``, first removing every analysis in ``replace`` (the stage's own)."""
    ran = [name for name in (run_node.get("analyses_ran") or []) if name not in replace]
    for name in names:
        if name not in ran:
            ran.append(name)
    store.run("upsert_run", {"id": run_node["id"], "props": {"analyses_ran": ran}})
    return ran


def _manifest_generation(manifest: Mapping[str, Any]) -> int | None:
    """The highest generation recorded in ``manifest.json``, or ``None`` when it records none."""
    numbers = [int(g) for g in manifest.get("generations", {}) if str(g).isdigit()]
    return max(numbers) if numbers else None


def _graph_generation(run_dir: Path, run: str) -> int:
    """The latest generation from the graph, through a read-only open that is closed again."""
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        return int(_latest_run(store, run)["generation"])
    finally:
        store.close()


def _check_order(manifest: Mapping[str, Any], generation: int, stage: str) -> None:
    missing = missing_prerequisite(manifest, generation, stage)
    if missing is not None:
        raise UsageError(f"stage {stage} needs stage {missing} to finish first in generation {generation}; "
                         f"run {missing} first", code="usage.stage_order", field=missing)


def run_sources_dir(run_dir: Path) -> Path:
    """The profiles folder recorded in the run's ``run.toml`` as ``[sources] dir`` (Requirements 2.17, 2.18).

    Stages read profiles only from this folder, whatever the working folder or
    ``--sources-dir`` value. Raises ``UsageError`` when ``run.toml`` cannot be
    read, records no absolute folder, or names a folder that no longer exists.
    """
    path = Path(run_dir) / CONFIG_NAME
    try:
        data = tomllib.loads(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise UsageError(f"{CONFIG_NAME} of run {Path(run_dir).name!r} cannot be read: {exc}",
                         code="config.file") from None
    table = data.get("sources")
    value = table.get("dir") if isinstance(table, dict) else None
    if not isinstance(value, str) or not value.strip() or not Path(value).is_absolute():
        raise UsageError(f"sources.dir: {CONFIG_NAME} of run {Path(run_dir).name!r} records no absolute "
                         "profiles folder", code="config.sources", field="sources.dir")
    return check_sources_dir(Path(value))


def run_stage(stage: str, run_dir: Path, adapter: SourceAdapter, body: StageBody, *,
              clock: Clock = _utc_now, reads_profiles: bool = False, writes_graph: bool = True) -> CommandResult:
    """Run one stage of the run in ``run_dir`` with the shared checks and records.

    1. A stage whose prerequisite stage has not finished in the current
       generation is refused with USAGE naming the missing stage; the graph and
       the run folder are left unchanged (Requirement 1.7). The check uses
       ``manifest.json`` (and, only when the manifest records no generation, a
       read-only open of the graph that is closed again) before the graph is
       opened for writing, so a refused stage never writes to the ``.rl`` file
       and is refused even while another connection holds the graph.
    2. A stage whose analyses all fail ``applies`` is skipped: the reason is
       recorded in ``manifest.json`` and in ``analyses_skipped`` on the latest
       ``Run`` node, the result carries ``"skipped": true`` and the reason, and
       the exit code is OK; nothing else in the graph changes (Requirements
       1.15, 6.2, 6.3, 6.6). Analyses of a running stage that do not apply are
       recorded as skipped the same way.
    3. Otherwise the body runs. When it ends with OK, the stage's applying
       analyses that the body reports as ran (``StageOutcome.ran``; all of
       them when it reports none) are added to ``analyses_ran``, each at most
       once (Requirement
       6.5); when the body reports what ran, the stage's own analyses already
       in ``analyses_ran`` are removed first, and other stages' are kept; any other exit code leaves ``analyses_ran`` unchanged (Requirement
       6.7). OK, PARTIAL, AWAITING_MODEL and ERROR are recorded in
       ``manifest.json``; USAGE, LOCKED and NOT_APPROVED leave it unchanged.
       The record is merged into ``manifest.json`` as it stands after the
       body, so state the body stored there (model usage) is kept.

    A stage that reads source profiles passes ``reads_profiles=True``: the
    run's recorded ``[sources] dir`` is checked before the graph is opened for
    writing and handed to the body as ``ctx.sources_dir``; a folder that no
    longer exists exits USAGE naming it, with nothing changed (Requirements
    2.17, 2.18).

    A stage that only reads the graph (``export``, ``report``) passes
    ``writes_graph=False``: the graph is opened read-only, the body gets that
    store, and nothing is written to the ``.rl`` file. The stage's outcome,
    its analyses and any skip reasons are recorded in ``manifest.json`` only;
    ``analyses_ran`` and ``analyses_skipped`` on the ``Run`` node are left as
    they are. The ``.rl`` file is then byte-identical before and after the
    stage.
    """
    if stage not in PREREQUISITES:
        raise ValueError(f"unknown stage {stage!r}")
    run_dir = Path(run_dir)
    run = run_dir.name
    manifest = read_manifest(run_dir)
    started_at = _iso(clock())

    if not graph_path(run_dir).is_file():
        raise UsageError(f"run {run!r} has no graph file {graph_path(run_dir).name}; run init first",
                         code="usage.run", field="run")
    expected = _manifest_generation(manifest)
    if expected is None:
        expected = _graph_generation(run_dir, run)
    _check_order(manifest, expected, stage)
    sources_dir = run_sources_dir(run_dir) if reads_profiles else None

    declared = analyses_for_stage(stage)
    reasons = {spec.name: reason for spec in declared if (reason := skip_reason(spec, adapter)) is not None}
    running = tuple(spec for spec in declared if spec.name not in reasons)

    store = open_store(graph_path(run_dir), read_only=not writes_graph)
    try:
        run_node = _latest_run(store, run)
        generation = int(run_node["generation"])
        if generation != expected:
            # The graph is ahead of or behind manifest.json; the graph's generation decides.
            _check_order(manifest, generation, stage)

        if declared and not running:
            reason = "; ".join(reasons[spec.name] for spec in declared)
            if writes_graph:
                _record_skips(store, run_node, reasons)
            record_stage(manifest, generation, stage, status="skipped", exit_code=ExitCode.OK,
                         started_at=started_at, finished_at=_iso(clock()), reason=reason,
                         skipped_analyses=reasons)
            write_manifest(run_dir, manifest)
            return CommandResult(result={"stage": stage, "skipped": True, "reason": reason,
                                         "analyses": [spec.name for spec in declared]},
                                 run=run, generation=generation, text=f"{stage}: skipped: {reason}")

        ctx = StageContext(stage=stage, run=run, run_dir=run_dir, generation=generation, run_id=run_node["id"],
                           store=store, adapter=adapter, analyses=running, sources_dir=sources_dir)

        def finish(exit_code: ExitCode, analyses: list[str] | None) -> None:
            # Records only outcomes that may touch the run folder; skip records go with them.
            status = RECORDED_STATUS.get(exit_code)
            if status is None:
                return
            if reasons and writes_graph:
                _record_skips(store, run_node, reasons)
            # The body may have stored other state in manifest.json (model usage); re-read it so only the
            # stage record is merged in.
            try:
                current = read_manifest(run_dir)
            except UsageError:
                current = manifest
            record_stage(current, generation, stage, status=status, exit_code=exit_code,
                         started_at=started_at, finished_at=_iso(clock()), analyses=analyses,
                         skipped_analyses=reasons)
            write_manifest(run_dir, current)

        try:
            outcome = body(ctx)
        except Exception as exc:
            finish(exit_code_for(exc), None)
            raise

        exit_code = ExitCode(outcome.exit_code)
        names = [spec.name for spec in running if outcome.ran is None or spec.name in outcome.ran]
        if not writes_graph:
            pass  # a read-only stage records its analyses in manifest.json only
        elif exit_code == ExitCode.OK and outcome.ran is not None:
            # The body reported what ran: the stage's own analyses are replaced, others kept.
            _record_ran(store, run_node, names, replace=tuple(spec.name for spec in declared))
        elif exit_code == ExitCode.OK and names:
            _record_ran(store, run_node, names)
        finish(exit_code, names if exit_code == ExitCode.OK else None)
        result = {"stage": stage, "skipped": False} | dict(outcome.result)
        if reasons:
            # The same reasons recorded on the Run node are printed with the result (Requirement 6.6).
            result["skipped_analyses"] = dict(reasons)
        return CommandResult(result=result, exit_code=exit_code, run=run, generation=generation,
                             warnings=list(outcome.warnings), errors=list(outcome.errors))
    finally:
        store.close()


# ---------------------------------------------------------------------------
# Run folder subcommands: init, status, query
# ---------------------------------------------------------------------------

CONFIG_NAME = "run.toml"
MODEL_DIR = "model"
RESPONSE_NAME = "response.txt"
META_NAME = "meta.json"
NODE_LABELS: tuple[str, ...] = ("Source", "Run", "Document", "Claim", "Statement")
RUN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def run_id(run: str, generation: int) -> str:
    """The ``Run`` node id of a generation, ``<run>-g0001``."""
    return f"{run}-g{generation:04d}"


def check_run_name(run: str) -> str:
    """Return ``run`` when it can name a run folder; raise ``UsageError`` (field ``run``) otherwise."""
    if not RUN_NAME.fullmatch(run):
        raise UsageError(f"run name {run!r} must be 1 to 64 letters, digits, '-' or '_', "
                         "starting with a letter or digit", code="usage.run", field="run")
    return run


def _run_dir(ctx: Context, run: str) -> Path:
    return Path(ctx.runs_dir) / check_run_name(run)


def _package_version(name: str) -> str:
    import importlib.metadata  # noqa: PLC0415

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


# -- init -------------------------------------------------------------------


def _date_value(value: str) -> Any:
    """A date option as a date; text that is not a date is passed on so the configuration check names it."""
    try:
        return date.fromisoformat(value)
    except ValueError:
        return value


def _set(data: dict[str, Any], table: str, key: str, value: Any) -> None:
    # A table that is present but not a table is left for the configuration check to reject.
    target = data.setdefault(table, {})
    if isinstance(target, dict):
        target[key] = value


def _read_config_file(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError:
        raise UsageError(f"--from-config: run configuration {str(path)!r} cannot be read",
                         code="config.file", field="from_config") from None
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise UsageError(f"--from-config: run configuration {str(path)!r} is not valid UTF-8",
                         code="config.file", field="from_config") from None
    except tomllib.TOMLDecodeError as exc:
        raise UsageError(f"--from-config: run configuration {str(path)!r} is not valid TOML: {exc}",
                         code="config.file", field="from_config") from None


def init_config_data(args: argparse.Namespace, run: str) -> tuple[dict[str, Any], Path]:
    """The ``run.toml`` data for ``init``, and the folder its relative paths are read from.

    Starts from ``--from-config`` when given (relative paths in it are read
    from the file's folder), then applies each option that was given. The run
    name in a configuration file must equal ``<run>``.
    """
    if args.from_config is not None:
        path = Path(args.from_config)
        data = _read_config_file(path)
        base_dir = path.parent
        table = data.get("run")
        if isinstance(table, dict) and "name" in table and table["name"] != run:
            raise UsageError(f"run.name {table['name']!r} in {str(path)!r} differs from the run name {run!r}",
                             code="config.run", field="run.name")
    else:
        data = {}
        base_dir = Path.cwd()
    _set(data, "run", "name", run)
    options = (("adapter", "run", "adapter"), ("topic", "run", "topic"), ("subject", "subject", "name"))
    for attr, table, key in options:
        value = getattr(args, attr)
        if value is not None:
            _set(data, table, key, value)
    if args.alias:
        _set(data, "subject", "aliases", list(args.alias))
    for attr in ("start", "end", "event"):
        value = getattr(args, attr)
        if value is not None:
            _set(data, "window", attr, _date_value(value))
    if args.sources:
        keys = [key.strip() for value in args.sources for key in value.split(",") if key.strip()]
        _set(data, "sources", "include", keys)
    if args.seed:
        seeds = data.get("seeds", {})
        existing = seeds.get("urls", []) if isinstance(seeds, dict) else []
        _set(data, "seeds", "urls", [*(existing if isinstance(existing, list) else []), *args.seed])
    if args.link_list is not None:
        _set(data, "link_list", "path", str((Path.cwd() / args.link_list).resolve()))
    if args.archive_fallback:
        _set(data, "collect", "archive_fallback", True)
    # Set by trace <url> only (Requirement 11.8); init itself has no such options.
    if getattr(args, "keywords_any", None):
        _set(data, "relevance", "keywords_any", list(args.keywords_any))
    if getattr(args, "listing_prefilter", None) is not None:
        _set(data, "relevance", "listing_prefilter", bool(args.listing_prefilter))
    sources = data.get("sources")
    if not (isinstance(sources, dict) and "dir" in sources):
        # Requirement 2.16: a [sources] dir in the configuration file wins; otherwise --sources-dir,
        # read from the working folder (default ./sources).
        option = Path(getattr(args, "sources_dir", None) or DEFAULT_SOURCES_DIR)
        _set(data, "sources", "dir", os.path.abspath(Path.cwd() / option))
    return data, base_dir


def _with_absolute_link_list(config: RunConfig, base_dir: Path) -> RunConfig:
    # run.toml lives in the run folder, so a link list path relative to the configuration file is written absolute.
    path = config.link_list.path
    if path is None or path.is_absolute():
        return config
    return replace(config, link_list=replace(config.link_list, path=(base_dir / path).resolve()))


def _run_node_props(config: RunConfig, adapter: SourceAdapter, created_at: str, config_text: str) -> dict[str, Any]:
    """Properties of the generation 1 ``Run`` node written by ``init`` (Requirement 4.7)."""
    import hashlib  # noqa: PLC0415

    from tracehound import __version__  # noqa: PLC0415

    window = config.window
    return {
        "name": config.name, "generation": 1, "created_at": created_at,
        "adapter": config.adapter, "domain": adapter.domain, "topic": config.topic,
        "subject": config.subject.name, "aliases": list(config.subject.aliases),
        "window_start": window.start.isoformat(), "window_end": window.end.isoformat(),
        "timezone": window.timezone,
        "event_date": window.event.isoformat() if window.event is not None else None,
        "config_sha256": hashlib.sha256(config_text.encode("utf-8")).hexdigest(),
        "tracehound_version": __version__, "relate_version": _package_version("relate-db"),
        "model_provider": config.model.provider,
        "model_name": config.model.http.model if config.model.http is not None else None,
        "model_requests": 0, "model_input_tokens": 0, "model_output_tokens": 0,
        "model_tokens_estimated": False, "model_requests_total": 0,
        "model_input_tokens_total": 0, "model_output_tokens_total": 0,
        "model_failed_batches": 0, "model_failed_batches_total": 0,
        "tone_failed_batches": 0, "claims_failed_batches": 0, "tone_rated_by_three": 0,
        "analyses_ran": [], "analyses_skipped": "{}", "new_documents": 0,
        "archive_fallback": config.collect.archive_fallback, "documents_archived": 0,
        "seed_urls": list(config.seeds.urls),
        "linklist_name": config.link_list.path.name if config.link_list.path is not None else None,
    }


def _init_handler(args: argparse.Namespace, ctx: Context, *, clock: Clock = _utc_now) -> CommandResult:
    """``tracehound init <run>`` (Requirements 2.1, 2.6, 2.14, 2.15, 4.7, 5.9).

    Every check runs before anything is written: the run name, an existing
    run folder, the whole configuration, the adapter and the included source
    profiles. A rejected configuration exits USAGE and leaves no run folder,
    ``run.toml`` or graph behind.
    """
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.config import check_run_sources, parse_run_config, render_run_config  # noqa: PLC0415

    run = check_run_name(args.run)
    run_dir = Path(ctx.runs_dir) / run
    if run_dir.exists():
        raise UsageError(f"run {run!r} already exists in {str(ctx.runs_dir)!r}", code="usage.run", field="run")

    data, base_dir = init_config_data(args, run)
    config = _with_absolute_link_list(parse_run_config(data, base_dir=base_dir), base_dir)
    check_run_sources(config)
    adapter = get_adapter(config.adapter)
    config_text = render_run_config(config)
    created_at = _iso(clock())
    rid = run_id(run, 1)

    run_dir.mkdir(parents=True)
    try:
        (run_dir / CONFIG_NAME).write_text(config_text, encoding="utf-8", newline="\n")
        store = open_store(graph_path(run_dir))
        try:
            store.ensure_schema()
            store.run("upsert_run", {"id": rid, "props": _run_node_props(config, adapter, created_at, config_text)})
        finally:
            store.close()
        manifest = new_manifest(run)
        manifest["adapter"] = config.adapter
        manifest["generation"] = 1
        entry = generation_entry(manifest, 1)
        entry["created_at"] = created_at
        entry["fetch_policy"] = {"archive_fallback": config.collect.archive_fallback}
        record_stage(manifest, 1, "init", status="ok", exit_code=ExitCode.OK,
                     started_at=created_at, finished_at=_iso(clock()))
        write_manifest(run_dir, manifest)
    except BaseException:
        # The folder was created by this command; a failed init leaves nothing behind.
        shutil.rmtree(run_dir, ignore_errors=True)
        raise

    result = {"run_dir": run_dir.as_posix(), "config": CONFIG_NAME, "graph": graph_path(run_dir).name,
              "run_id": rid, "adapter": config.adapter, "domain": adapter.domain,
              "sources": list(config.sources.include), "sources_dir": str(config.sources.dir),
              "archive_fallback": config.collect.archive_fallback}
    return CommandResult(result=result, run=run, generation=1,
                         text=f"initialised run {run} in {run_dir.as_posix()} (adapter {config.adapter}, generation 1)")


def _configure_init(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name; the run folder is <runs-dir>/<run>")
    parser.add_argument("--from-config", default=None, metavar="PATH",
                        help="start from this run configuration file; options given here override its values")
    parser.add_argument("--adapter", default=None, metavar="NAME", help="adapter for the run (run.adapter)")
    parser.add_argument("--topic", default=None, help="the topic in your wording (run.topic)")
    parser.add_argument("--subject", default=None, help="the subject's name (subject.name)")
    parser.add_argument("--alias", action="append", default=[], help="another name for the subject (repeatable)")
    parser.add_argument("--start", default=None, metavar="DATE", help="first day of the window, YYYY-MM-DD")
    parser.add_argument("--end", default=None, metavar="DATE", help="last day of the window, YYYY-MM-DD")
    parser.add_argument("--event", default=None, metavar="DATE", help="optional event date within the window")
    parser.add_argument("--sources", action="append", default=[], metavar="KEYS",
                        help="source profile keys, comma-separated (repeatable)")
    parser.add_argument("--seed", action="append", default=[], metavar="URL", help="a seed URL (repeatable)")
    parser.add_argument("--link-list", default=None, metavar="PATH", help="a list of URLs to measure recall against")
    parser.add_argument("--archive-fallback", action="store_true", default=False,
                        help="read failed, robots-allowed pages from the Internet Archive (off by default)")


# -- status -----------------------------------------------------------------


def pending_model_requests(run_dir: Path) -> list[dict[str, str]]:
    """Model requests under ``model/<stage>/<request folder>/`` handed to the agent and not answered yet.

    A folder counts as pending only when its ``meta.json`` status is
    ``pending`` and it has no ``response.txt``, so a failed or invalid call is
    not shown as awaiting an answer.
    """
    root = Path(run_dir) / MODEL_DIR
    if not root.is_dir():
        return []
    pending = []
    for stage_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        for request_dir in sorted(p for p in stage_dir.iterdir() if p.is_dir()):
            if (request_dir / RESPONSE_NAME).is_file():
                continue
            try:
                meta = json.loads((request_dir / META_NAME).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(meta, dict) and meta.get("status") == "pending":
                pending.append({"stage": stage_dir.name, "request_id": request_dir.name})
    return pending


def _open_existing(run_dir: Path, *, read_only: bool) -> GraphStore:
    if not graph_path(run_dir).is_file():
        raise UsageError(f"run {run_dir.name!r} has no graph file {graph_path(run_dir).name}; run init first",
                         code="usage.run", field="run")
    return open_store(graph_path(run_dir), read_only=read_only)


def _status_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound status <run>`` (Requirement 1.11).

    Prints the current generation, the status of each stage in it, the count
    of nodes of each type, the pending model requests and, for each analysis,
    whether it applies to the run's adapter. Opens the graph read-only.
    """
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415

    run_dir = _run_dir(ctx, args.run)
    manifest = read_manifest(run_dir)
    store = _open_existing(run_dir, read_only=True)
    try:
        run_node = _latest_run(store, run_dir.name)
        count_rows = store.read("node_counts")
    finally:
        store.close()

    generation = int(run_node["generation"])
    adapter = get_adapter(run_node["adapter"])
    stages = {}
    for stage in STAGES:
        # init runs once per run, in generation 1.
        status = stage_status(manifest, 1 if stage == "init" else generation, stage)
        stages[stage] = status or "not_run"
    counts = {label: 0 for label in NODE_LABELS} | {str(r["label"]): int(r["count"]) for r in count_rows}
    pending = pending_model_requests(run_dir)
    analyses = [{"name": spec.name, "stage": spec.stage, "applies": (reason := skip_reason(spec, adapter)) is None,
                 "reason": reason} for spec in ANALYSES]
    result = {
        "generation": generation, "run_id": run_node["id"], "adapter": run_node["adapter"],
        "domain": adapter.domain, "stages": stages, "counts": counts,
        "pending_model_requests": len(pending), "pending": pending,
        "analyses_apply": [a["name"] for a in analyses if a["applies"]], "analyses": analyses,
        "analyses_ran": list(run_node.get("analyses_ran") or []),
        "analyses_skipped": _skipped_map(run_node.get("analyses_skipped")),
    }
    lines = [f"run {run_dir.name}, generation {generation}, adapter {run_node['adapter']} ({adapter.domain})",
             "stages: " + ", ".join(f"{s} {v}" for s, v in stages.items()),
             "nodes: " + ", ".join(f"{label} {n}" for label, n in counts.items()),
             f"pending model requests: {len(pending)}",
             "analyses that apply: " + (", ".join(result["analyses_apply"]) or "none")]
    return CommandResult(result=result, run=run_dir.name, generation=generation, text="\n".join(lines))


def _configure_run_only(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")


# -- query ------------------------------------------------------------------


def parse_query_params(values: list[str]) -> dict[str, Any]:
    """``key=value`` options as a parameter map. A value that is valid JSON is read as JSON, otherwise as text."""
    params: dict[str, Any] = {}
    for item in values:
        key, sep, value = item.partition("=")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise UsageError(f"--param {item!r} must have the form key=value", code="usage.query_params",
                             field="param")
        if key in params:
            raise UsageError(f"--param {key!r} is given more than once", code="usage.query_params", field="param")
        try:
            params[key] = json.loads(value)
        except json.JSONDecodeError:
            params[key] = value
    return params


def _query_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound query <run> <name>`` (Requirements 1.9, 1.16, 3.15).

    Runs one named read query over the run's graph, opened read-only, and
    prints its rows, at most ``--limit`` of them. An unknown name, a write
    query or parameters that differ from the query's header exit USAGE before
    the graph is opened.
    """
    if args.limit is not None and args.limit < 0:
        raise UsageError("--limit must be a whole number of at least 0", code="usage.arguments", field="limit")
    run_dir = _run_dir(ctx, args.run)
    infos = {info.name: info for info in list_queries()}
    info = infos.get(args.name)
    if info is None:
        raise UsageError(f"no saved query named {args.name!r}", code="usage.query", field="name")
    if info.is_write:
        raise UsageError(f"query {args.name} is a write query; tracehound query runs read queries only",
                         code="usage.query_mode", field="name")
    params = parse_query_params(args.param)
    try:
        check_params(info, params)
    except StoreError as exc:
        raise UsageError(exc.message, code="usage.query_params", field="param") from None
    read_manifest(run_dir)

    store = _open_existing(run_dir, read_only=True)
    try:
        rows = store.read(args.name, params or None)
        latest = store.read("run_info")
    finally:
        store.close()
    shown = rows if args.limit is None else rows[: args.limit]
    generation = int(latest[0]["generation"]) if latest else None
    result = {"query": args.name, "returns": info.header, "params": params, "rows": shown,
              "row_count": len(rows), "limited": len(shown) < len(rows)}
    text = "\n".join(json.dumps(row, ensure_ascii=False, sort_keys=True, default=str) for row in shown)
    return CommandResult(result=result, run=run_dir.name, generation=generation, text=text)


def _configure_query(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("name", help="name of a saved read query")
    parser.add_argument("--param", action="append", default=[], metavar="KEY=VALUE",
                        help="a query parameter (repeatable); a value that is valid JSON is read as JSON")
    parser.add_argument("--limit", type=int, default=None, metavar="N", help="print at most N rows")


# -- run --------------------------------------------------------------------

# The stages ``tracehound run`` runs, in order.
PIPELINE: tuple[str, ...] = ("collect", "cite", "claims", "resolve", "tone", "language", "rank", "export", "report")

# Exit codes after which ``run`` goes on to the next stage. Any other code stops it, and ``run`` returns that code.
CONTINUE_CODES = frozenset({ExitCode.OK, ExitCode.PARTIAL})


def stage_argv(stage: str, args: argparse.Namespace) -> list[str]:
    """The arguments ``run`` passes to one stage: the run name and the ``run`` options that stage takes."""
    argv = [args.run]
    if stage == "collect":
        if args.offline:
            argv.append("--offline")
        for url in args.seed:
            argv += ["--seed", url]
        if args.link_list is not None:
            argv += ["--link-list", args.link_list]
        if args.archive_fallback:
            argv.append("--archive-fallback")
        for key in getattr(args, "source", None) or []:
            argv += ["--source", key]
    elif stage == "cite" and args.offline:
        argv.append("--offline")
    elif stage in ("claims", "tone") and args.approve_model_calls:
        argv.append("--approve-model-calls")
    return argv


def _stage_status(outcome: CommandResult) -> str:
    code = ExitCode(outcome.exit_code)
    if code == ExitCode.OK:
        return "skipped" if outcome.result.get("skipped") else "ok"
    return code.name.lower()


def _finished_moment(record: Any) -> datetime | None:
    if not isinstance(record, dict):
        return None
    try:
        return datetime.fromisoformat(str(record.get("finished_at")))
    except ValueError:
        return None


def _resumable(records: Mapping[str, Any], stage: str) -> bool:
    """Whether ``run`` may skip ``stage``: it finished ``ok`` or ``skipped`` in the current generation and no
    earlier stage of the pipeline finished after it. A ``partial`` stage is run again."""
    record = records.get(stage)
    if not isinstance(record, dict) or record.get("status") not in ("ok", "skipped"):
        return False
    finished = _finished_moment(record)
    if finished is None:
        return False
    for earlier in PIPELINE[:PIPELINE.index(stage)]:
        moment = _finished_moment(records.get(earlier))
        if moment is not None and moment > finished:
            return False
    return True


def _run_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound run <run>``: every stage from ``collect`` to ``report`` in order, resuming where the run
    left off.

    A stage already finished (``ok`` or ``skipped`` in ``manifest.json``) in
    the current generation is not run again when no earlier stage finished
    after it (``finished_at``); it is listed with its recorded status and
    ``"already_finished": true``. A stage recorded as ``partial`` is run
    again, and once any stage runs, every later stage runs too. So a run
    stopped for model answers resumes at the stage that awaited them, a stage
    run again by hand makes ``run`` redo every stage after it, and a second
    ``run`` of a finished run changes nothing.

    Each stage that runs goes through its own subcommand handler, and so through
    ``run_stage``, with the options given here that it takes: ``--offline``,
    ``--seed``, ``--link-list`` and ``--archive-fallback`` for ``collect``,
    ``--offline`` for ``cite``, ``--approve-model-calls`` for ``claims`` and ``tone``. A skipped stage
    (exit OK, ``"skipped": true``) and a PARTIAL stage are followed by the
    next stage. Any other exit code stops the run at that stage and is
    returned: AWAITING_MODEL when the agent provider wrote requests that need
    answers (run again after answering them), NOT_APPROVED, USAGE, LOCKED or
    ERROR. The result lists each stage that ran with its exit code and status,
    the stage it stopped at and the stages not run.
    """
    from tracehound.cli import registered_commands  # noqa: PLC0415
    from tracehound.cli import _Parser  # noqa: PLC0415
    from tracehound.errors import error_entry  # noqa: PLC0415

    run_dir = _run_dir(ctx, args.run)
    read_manifest(run_dir)
    commands = registered_commands()
    stages: list[dict[str, Any]] = []
    warnings: list[str] = []
    errors: list[dict[str, str]] = []
    exit_code = ExitCode.OK
    stopped_at: str | None = None
    generation: int | None = None
    rerun_rest = False   # once a stage runs, every later stage runs
    for stage in PIPELINE:
        manifest = read_manifest(run_dir)
        current = _manifest_generation(manifest)
        if current is None:
            current = _graph_generation(run_dir, run_dir.name)
        records = manifest["generations"].get(str(current), {}).get("stages", {})
        record = records.get(stage)
        if not rerun_rest and _resumable(records, stage):
            # Finished in this generation by an earlier run or stage command, after every earlier stage.
            generation = current
            entry = {"stage": stage, "exit_code": int(record.get("exit_code", 0)), "status": record["status"],
                     "already_finished": True}
            stages.append(entry)
            continue
        rerun_rest = True
        command = commands[stage]
        parser = _Parser(prog=f"tracehound {stage}")
        command.configure(parser)
        stage_args = parser.parse_args(stage_argv(stage, args))
        for name in ("json", "quiet", "runs_dir", "sources_dir"):
            setattr(stage_args, name, getattr(ctx, name))
        try:
            outcome = command.handler(stage_args, ctx)
        except Exception as exc:  # the stage's failure becomes its exit code, as the CLI maps it
            if not isinstance(exc, TracehoundError):
                ctx.log.error("unexpected error in %s", stage, exc_info=True)
            outcome = CommandResult(exit_code=exit_code_for(exc), errors=[error_entry(exc)])
        code = ExitCode(outcome.exit_code)
        if outcome.generation is not None:
            generation = outcome.generation
        entry: dict[str, Any] = {"stage": stage, "exit_code": int(code), "status": _stage_status(outcome)}
        if outcome.result.get("skipped") and outcome.result.get("reason"):
            entry["reason"] = outcome.result["reason"]
        stages.append(entry)
        warnings += [f"{stage}: {w}" for w in outcome.warnings]
        errors += [dict(e, stage=stage) for e in outcome.errors]
        ctx.log.info("run: %s %s", stage, entry["status"])
        if code not in CONTINUE_CODES:
            exit_code = code
            stopped_at = stage
            break
        if code == ExitCode.PARTIAL:
            exit_code = ExitCode.PARTIAL
    not_run = list(PIPELINE[len(stages):])
    result = {"stages": stages, "stopped_at": stopped_at, "not_run": not_run}
    lines = [f"{e['stage']}: {e['status']} (exit {e['exit_code']})"
             + (", already finished" if e.get("already_finished") else "") for e in stages]
    if stopped_at is not None:
        lines.append(f"stopped at {stopped_at}; not run: {', '.join(not_run) or 'none'}")
        if exit_code == ExitCode.AWAITING_MODEL:
            lines.append(f"answer the requests under {MODEL_DIR}/ and run again")
    return CommandResult(result=result, exit_code=exit_code, run=run_dir.name, generation=generation,
                         warnings=warnings, errors=errors, text="\n".join(lines))


def _configure_run(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--offline", action="store_true", default=False,
                        help="collect, and cite's adapter lookups, read only from the run's cache; nothing is requested")
    parser.add_argument("--approve-model-calls", action="store_true", default=False,
                        help="approve the planned model calls of claims and tone")
    parser.add_argument("--seed", action="append", default=[], metavar="URL",
                        help="collect also reads this document URL and walks upstream from it (repeatable)")
    parser.add_argument("--link-list", default=None, metavar="PATH",
                        help="collect measures recall against this list of URLs")
    parser.add_argument("--archive-fallback", action="store_true", default=False,
                        help="collect reads failed, robots-allowed pages from the Internet Archive (off by default)")


register(Command(name="init", help="create a run folder, its run.toml, its graph and the generation 1 Run node",
                 configure=_configure_init, handler=_init_handler))
register(Command(name="status",
                 help="show the generation, stage status, node counts, pending model requests and analyses that apply",
                 configure=_configure_run_only, handler=_status_handler))
register(Command(name="query", help="run one saved read query over a run's graph",
                 configure=_configure_query, handler=_query_handler))
register(Command(name="run", help="run every stage from collect to report in order, stopping at the first that "
                                  "awaits model answers or fails",
                 configure=_configure_run, handler=_run_handler))



# ---------------------------------------------------------------------------
# Generations and snapshots (Requirements 4.7, 32.1, 32.8-32.11)
# ---------------------------------------------------------------------------

SNAPSHOTS_DIR = "snapshots"
# Per-generation counters on the Run node, reset when a generation begins; the *_total ones are kept.
GENERATION_COUNTERS: tuple[str, ...] = ("model_requests", "model_input_tokens", "model_output_tokens",
                                        "model_failed_batches", "tone_failed_batches", "claims_failed_batches",
                                        "documents_archived", "new_documents")


@dataclass(frozen=True)
class Generation:
    """One generation of a run: 1 for ``init``, one more per ``update``."""

    number: int
    run_id: str
    created_at: str
    snapshot: Path | None    # the previous generation's snapshot graph, when one was taken
    finished: bool


def snapshot_path(run_dir: Path, number: int) -> Path:
    """The snapshot graph of generation ``number``: ``snapshots/g<NNNN>/<run>.rl``."""
    run_dir = Path(run_dir)
    return run_dir / SNAPSHOTS_DIR / f"g{number:04d}" / f"{run_dir.name}{GRAPH_SUFFIX}"


def _generation_finished(manifest: Mapping[str, Any], number: int) -> bool:
    entry = manifest.get("generations", {}).get(str(number), {})
    return bool(entry.get("finished_at")) or stage_status(manifest, number, "report") in FINISHED


def _pending_stage(manifest: Mapping[str, Any], number: int) -> str:
    for stage in PIPELINE:
        if stage_status(manifest, number, stage) not in FINISHED:
            return stage
    return "report"


def current_generation(run_dir: Path) -> Generation:
    """The run's latest generation, from ``manifest.json`` and the latest ``Run`` node (read-only open)."""
    run_dir = Path(run_dir)
    manifest = read_manifest(run_dir)
    number = _manifest_generation(manifest)
    if number is None:
        number = _graph_generation(run_dir, run_dir.name)
    entry = manifest["generations"].get(str(number), {})
    previous = snapshot_path(run_dir, number - 1) if number > 1 else None
    return Generation(number=number, run_id=run_id(run_dir.name, number),
                      created_at=str(entry.get("created_at") or ""),
                      snapshot=previous if previous is not None and previous.is_file() else None,
                      finished=_generation_finished(manifest, number))


def begin_generation(run_dir: Path, config: RunConfig, store_path: Path, *, clock: Clock = _utc_now) -> Generation:
    """Snapshot the finished current generation and write the next generation's ``Run`` node.

    USAGE when a stage of the current generation has not finished; LOCKED when
    another connection holds the store (nothing is written in either case).
    The snapshot folder holds the graph, ``manifest.json`` and ``report.json``
    of the generation it preserves.
    """
    run_dir = Path(run_dir)
    manifest = read_manifest(run_dir)
    gen = current_generation(run_dir)
    if not gen.finished:
        stage = _pending_stage(manifest, gen.number)
        raise UsageError(f"generation {gen.number} of run {run_dir.name!r} has not finished (stage {stage} is "
                         "pending); run update again to continue it", code="usage.generation", field=stage)
    open_store(store_path, read_only=True).close()     # LOCKED here when another connection holds the store
    target = snapshot_path(run_dir, gen.number)
    folder = target.parent
    if folder.exists():
        shutil.rmtree(folder)                           # a snapshot left by an attempt that did not finish
    folder.mkdir(parents=True)
    created_at = _iso(clock())
    number = gen.number + 1
    try:
        from tracehound.graph.interface import snapshot_store  # noqa: PLC0415

        snapshot_store(store_path, target)
        shutil.copy2(manifest_path(run_dir), folder / MANIFEST_NAME)
        report_json = run_dir / "report" / "report.json"
        if report_json.is_file():
            shutil.copy2(report_json, folder / "report.json")
        store = open_store(store_path)
        try:
            previous = _latest_run(store, run_dir.name)
            props = {k: v for k, v in previous.items() if k != "id" and v is not None}
            props |= {name: 0 for name in GENERATION_COUNTERS}
            props |= {"generation": number, "created_at": created_at,
                      "window_end": config.window.end.isoformat()}
            store.run("upsert_run", {"id": run_id(run_dir.name, number), "props": props})
        finally:
            store.close()
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    old = manifest["generations"].get(str(gen.number), {})
    manifest["generation"] = number
    entry = generation_entry(manifest, number)
    entry["created_at"] = created_at
    if "fetch_policy" in old:
        entry["fetch_policy"] = dict(old["fetch_policy"])
    write_manifest(run_dir, manifest)
    return Generation(number=number, run_id=run_id(run_dir.name, number), created_at=created_at,
                      snapshot=target, finished=False)


def finish_generation(run_dir: Path, gen: Generation, *, clock: Clock = _utc_now) -> None:
    """Record in ``manifest.json`` that ``gen`` finished."""
    manifest = read_manifest(run_dir)
    generation_entry(manifest, gen.number)["finished_at"] = _iso(clock())
    write_manifest(run_dir, manifest)

__all__ = [
    "CONFIG_NAME", "FINISHED", "Generation", "begin_generation", "current_generation",
    "finish_generation", "snapshot_path", "MANIFEST_NAME", "NODE_LABELS", "PIPELINE", "PREREQUISITES", "STAGES", "StageBody",
    "StageContext", "StageOutcome", "check_run_name", "generation_entry", "graph_path", "init_config_data",
    "manifest_path", "missing_prerequisite", "new_manifest", "parse_query_params", "pending_model_requests",
    "read_manifest", "record_stage", "run_id", "run_sources_dir", "run_stage", "stage_argv", "stage_status", "write_manifest",
]
