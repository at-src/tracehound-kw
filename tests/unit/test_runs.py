"""Unit tests for the manifest helpers and the shared stage runner (runs.py).

The runner is driven with test-only stage bodies on a temporary run folder and
stub adapters declared here; no real stage subcommand is used.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from tracehound.errors import AwaitingModel, ExitCode, StoreError, UsageError
from tracehound.graph.interface import open_store
from tracehound.runs import (
    StageOutcome,
    graph_path,
    missing_prerequisite,
    new_manifest,
    read_manifest,
    record_stage,
    run_stage,
    stage_status,
    write_manifest,
)

T0 = "2025-04-01T00:00:00Z"


@dataclass
class StubAdapter:
    """Stands in for an adapter: the runner reads only ``domain`` and ``analyses``."""

    domain: str
    analyses: frozenset[str]


NEWS = StubAdapter("news", frozenset({"citations", "claims", "resolution", "statements", "tone", "language",
                                      "rank", "timeline", "event", "region", "findings"}))
PAPERS = StubAdapter("papers", frozenset({"citations", "claims", "resolution", "statements", "rank",
                                          "timeline", "event", "region", "findings"}))


def _clock():
    return datetime(2025, 4, 2, 12, 0, tzinfo=UTC)


@pytest.fixture
def run_dir(tmp_path):
    """A run folder with a graph holding one Source, one Document and the generation 1 Run node,
    and a manifest in which init has finished."""
    folder = tmp_path / "runs" / "demo"
    folder.mkdir(parents=True)
    store = open_store(graph_path(folder))
    try:
        store.ensure_schema()
        store.write("upsert_sources", [{"key": "examplewire", "name": "Example Wire", "region": "north",
                                        "kind": "news service", "in_corpus": True,
                                        "access_status": "open", "access_note": None}])
        store.run("upsert_run", {"id": "demo-g0001", "props": {"name": "demo", "generation": 1,
                                                               "adapter": "stub", "created_at": T0}})
    finally:
        store.close()
    manifest = new_manifest("demo")
    record_stage(manifest, 1, "init", status="ok", exit_code=0, started_at=T0, finished_at=T0)
    write_manifest(folder, manifest)
    return folder


def _finish(run_dir, *stages):
    manifest = read_manifest(run_dir)
    for stage in stages:
        record_stage(manifest, 1, stage, status="ok", exit_code=0, started_at=T0, finished_at=T0)
    write_manifest(run_dir, manifest)


def _run_node(run_dir):
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        return store.read("run_info")[0]
    finally:
        store.close()


def _graph(run_dir, *, without_run=False):
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        nodes = store.read("graph_nodes")
        rels = store.read("graph_relationships")
    finally:
        store.close()
    if without_run:
        nodes = [n for n in nodes if n["label"] != "Run"]
    return nodes, rels


def _ok_body(calls):
    def body(ctx):
        calls.append(ctx)
        return StageOutcome(result={"written": 0})
    return body


def test_skipped_stage_records_reason_and_leaves_graph_unchanged(run_dir):
    """A stage whose analysis does not apply exits OK with skipped: true and the reason, records the stage
    as skipped in manifest.json and the reason on the latest Run node, and changes nothing else
    (Requirements 1.15, 6.2, 6.3, 6.6)."""
    _finish(run_dir, "collect")
    before = _graph(run_dir, without_run=True)
    calls = []

    outcome = run_stage("tone", run_dir, PAPERS, _ok_body(calls), clock=_clock)

    reason = "tone applies to files, news and posts; this run uses papers"
    assert calls == []
    assert outcome.exit_code == ExitCode.OK
    assert outcome.result["skipped"] is True and outcome.result["reason"] == reason
    assert outcome.run == "demo" and outcome.generation == 1
    record = read_manifest(run_dir)["generations"]["1"]["stages"]["tone"]
    assert record["status"] == "skipped" and record["reason"] == reason and record["exit_code"] == 0
    node = _run_node(run_dir)
    assert json.loads(node["analyses_skipped"]) == {"tone": reason}
    assert not node["analyses_ran"]
    assert _graph(run_dir, without_run=True) == before


def test_stage_skipped_when_adapter_does_not_allow_analysis(run_dir):
    """A core analysis the adapter does not allow is skipped with a reason naming the domains
    (Requirements 6.2, 6.3)."""
    _finish(run_dir, "collect", "cite")
    adapter = StubAdapter("fake", frozenset({"citations"}))
    outcome = run_stage("rank", run_dir, adapter, _ok_body([]), clock=_clock)
    assert outcome.result["skipped"] is True
    assert outcome.result["reason"] == "rank applies to every domain; this run uses fake, whose adapter does not allow rank"
    assert stage_status(read_manifest(run_dir), 1, "rank") == "skipped"


def test_finished_analysis_added_once_to_analyses_ran(run_dir):
    """An analysis that finishes with OK is added to analyses_ran once, even when its stage runs twice
    (Requirement 6.5)."""
    _finish(run_dir, "collect")
    calls = []
    for _ in range(2):
        outcome = run_stage("tone", run_dir, NEWS, _ok_body(calls), clock=_clock)
        assert outcome.exit_code == ExitCode.OK and outcome.result == {"stage": "tone", "skipped": False,
                                                                       "written": 0}
    assert [c.analyses[0].name for c in calls] == ["tone", "tone"]
    assert calls[0].generation == 1 and calls[0].run_id == "demo-g0001"
    assert _run_node(run_dir)["analyses_ran"] == ["tone"]
    record = read_manifest(run_dir)["generations"]["1"]["stages"]["tone"]
    assert record["status"] == "ok" and record["analyses"] == ["tone"]
    assert record["started_at"] == record["finished_at"] == "2025-04-02T12:00:00Z"


def test_stage_with_several_analyses_adds_each(run_dir):
    """A stage that runs several analyses adds every one that applies (Requirement 6.5)."""
    _finish(run_dir, "collect", "cite", "claims")
    run_stage("resolve", run_dir, NEWS, _ok_body([]), clock=_clock)
    assert _run_node(run_dir)["analyses_ran"] == ["resolution", "statements"]


def test_reported_analyses_replace_the_stages_own(run_dir):
    """A body that reports which analyses ran replaces its stage's analyses in analyses_ran; analyses
    of other stages are kept (Requirement 6.5)."""
    _finish(run_dir, "collect", "cite", "claims")
    run_stage("tone", run_dir, NEWS, _ok_body([]), clock=_clock)
    run_stage("resolve", run_dir, NEWS, _ok_body([]), clock=_clock)
    assert _run_node(run_dir)["analyses_ran"] == ["tone", "resolution", "statements"]
    run_stage("resolve", run_dir, NEWS, lambda ctx: StageOutcome(ran=["resolution"]), clock=_clock)
    assert _run_node(run_dir)["analyses_ran"] == ["tone", "resolution"]
    run_stage("resolve", run_dir, NEWS, lambda ctx: StageOutcome(ran=[]), clock=_clock)
    assert _run_node(run_dir)["analyses_ran"] == ["tone"]


def test_partly_applying_stage_runs_and_records_the_skipped_analysis(run_dir):
    """Analyses of a running stage that do not apply are recorded as skipped and not added to
    analyses_ran (Requirement 6.6)."""
    _finish(run_dir, "collect", "cite", "claims")
    adapter = StubAdapter("fake", frozenset({"resolution"}))
    calls = []
    run_stage("resolve", run_dir, adapter, _ok_body(calls), clock=_clock)
    assert [a.name for a in calls[0].analyses] == ["resolution"]
    node = _run_node(run_dir)
    assert node["analyses_ran"] == ["resolution"]
    assert set(json.loads(node["analyses_skipped"])) == {"statements"}


def test_partly_applying_stage_prints_the_skip_reasons(run_dir):
    """A running stage that skips some of its analyses prints each skipped analysis with the same
    reason recorded on the Run node (Requirement 6.6)."""
    _finish(run_dir, "collect", "cite", "claims")
    adapter = StubAdapter("fake", frozenset({"resolution"}))
    outcome = run_stage("resolve", run_dir, adapter, _ok_body([]), clock=_clock)
    recorded = json.loads(_run_node(run_dir)["analyses_skipped"])
    assert outcome.result["skipped"] is False
    assert outcome.result["skipped_analyses"] == recorded == {
        "statements": "statements applies to every domain; this run uses fake, whose adapter does not allow statements"}


@pytest.mark.parametrize("code", [ExitCode.PARTIAL, ExitCode.AWAITING_MODEL, ExitCode.ERROR])
def test_other_exit_codes_leave_analyses_ran_unchanged(run_dir, code):
    """A stage ending with any exit code other than OK leaves analyses_ran unchanged, and the outcome
    is recorded in manifest.json (Requirement 6.7)."""
    _finish(run_dir, "collect")
    outcome = run_stage("tone", run_dir, NEWS, lambda ctx: StageOutcome(exit_code=code), clock=_clock)
    assert outcome.exit_code == code
    assert not _run_node(run_dir)["analyses_ran"]
    assert read_manifest(run_dir)["generations"]["1"]["stages"]["tone"]["exit_code"] == int(code)


@pytest.mark.parametrize(("exc", "status"), [(AwaitingModel("pending"), "awaiting_model"),
                                             (StoreError("broken"), "error")])
def test_raising_body_is_recorded_and_reraised(run_dir, exc, status):
    """A body that raises leaves analyses_ran unchanged; awaiting and error outcomes are recorded
    (Requirement 6.7)."""
    _finish(run_dir, "collect")

    def body(ctx):
        raise exc

    with pytest.raises(type(exc)):
        run_stage("tone", run_dir, NEWS, body, clock=_clock)
    assert not _run_node(run_dir)["analyses_ran"]
    assert stage_status(read_manifest(run_dir), 1, "tone") == status


def test_usage_error_from_body_leaves_run_folder_and_graph_unchanged(run_dir):
    """A body that rejects its arguments with USAGE writes nothing to the manifest or the graph
    (Requirements 1.6, 6.7)."""
    _finish(run_dir, "collect", "cite", "claims")
    manifest_before = read_manifest(run_dir)
    graph_before = _graph(run_dir)

    def body(ctx):
        raise UsageError("bad option", field="x")

    with pytest.raises(UsageError):
        run_stage("resolve", run_dir, StubAdapter("fake", frozenset({"resolution"})), body, clock=_clock)
    assert read_manifest(run_dir) == manifest_before
    assert _graph(run_dir) == graph_before


@pytest.mark.parametrize(("stage", "done", "missing"), [
    ("tone", (), "collect"),
    ("cite", (), "collect"),
    ("resolve", ("collect", "cite"), "claims"),
    ("language", ("collect",), "claims"),
    ("export", ("collect", "cite"), "rank"),
    ("report", ("collect", "cite", "rank"), "export"),
])
def test_stage_before_its_prerequisite_is_refused(run_dir, stage, done, missing):
    """A stage run before a stage it needs has finished exits with USAGE naming the missing stage, and
    leaves the graph and manifest.json unchanged (Requirement 1.7)."""
    _finish(run_dir, *done)
    manifest_before = read_manifest(run_dir)
    graph_before = _graph(run_dir)
    calls = []
    with pytest.raises(UsageError) as caught:
        run_stage(stage, run_dir, NEWS, _ok_body(calls), clock=_clock)
    assert caught.value.field == missing and f"stage {missing}" in caught.value.message
    assert calls == []
    assert read_manifest(run_dir) == manifest_before
    assert _graph(run_dir) == graph_before


def test_failed_prerequisite_does_not_count_as_finished(run_dir):
    """Only ok, partial and skipped prerequisites count as finished (Requirement 1.7)."""
    manifest = read_manifest(run_dir)
    record_stage(manifest, 1, "collect", status="error", exit_code=1, started_at=T0, finished_at=T0)
    assert missing_prerequisite(manifest, 1, "tone") == "collect"
    for status in ("ok", "partial", "skipped"):
        record_stage(manifest, 1, "collect", status=status, exit_code=0, started_at=T0, finished_at=T0)
        assert missing_prerequisite(manifest, 1, "tone") is None


def test_skipped_prerequisite_allows_the_next_stage(run_dir):
    """A skipped stage counts as finished for later stages (Requirements 1.7, 6.3)."""
    _finish(run_dir, "collect", "cite")
    adapter = StubAdapter("fake", frozenset({"citations", "resolution"}))
    assert run_stage("claims", run_dir, adapter, _ok_body([]), clock=_clock).result["skipped"] is True
    calls = []
    outcome = run_stage("resolve", run_dir, adapter, _ok_body(calls), clock=_clock)
    assert outcome.exit_code == ExitCode.OK and len(calls) == 1


def test_missing_run_folder_or_manifest_is_a_usage_error(tmp_path):
    """A stage on a run folder without init exits with USAGE and creates nothing (Requirement 1.7)."""
    with pytest.raises(UsageError):
        run_stage("collect", tmp_path / "nothing", NEWS, _ok_body([]))
    folder = tmp_path / "bare"
    folder.mkdir()
    with pytest.raises(UsageError):
        run_stage("collect", folder, NEWS, _ok_body([]))
    write_manifest(folder, new_manifest("bare"))
    with pytest.raises(UsageError):
        run_stage("collect", folder, NEWS, _ok_body([]))
    assert sorted(p.name for p in folder.iterdir()) == ["manifest.json"]


def test_stage_without_analyses_runs_without_touching_analyses_ran(run_dir):
    """A stage that declares no analysis (collect) always runs and adds nothing to analyses_ran
    (Requirements 6.2, 6.5)."""
    calls = []
    outcome = run_stage("collect", run_dir, PAPERS, _ok_body(calls), clock=_clock)
    assert outcome.exit_code == ExitCode.OK and len(calls) == 1 and calls[0].analyses == ()
    assert not _run_node(run_dir)["analyses_ran"]
    assert stage_status(read_manifest(run_dir), 1, "collect") == "ok"


def test_out_of_order_stage_leaves_graph_file_byte_identical(run_dir):
    """A refused out-of-order stage leaves the .rl file byte for byte as it was (Requirement 1.7)."""
    before = graph_path(run_dir).read_bytes()
    with pytest.raises(UsageError) as caught:
        run_stage("tone", run_dir, NEWS, _ok_body([]), clock=_clock)
    assert caught.value.field == "collect"
    assert graph_path(run_dir).read_bytes() == before


def test_out_of_order_stage_is_usage_while_a_reader_holds_the_graph(run_dir):
    """With a read-only connection open on the graph, an out-of-order stage exits USAGE naming the
    missing stage, not LOCKED (Requirement 1.7)."""
    reader = open_store(graph_path(run_dir), read_only=True)
    try:
        with pytest.raises(UsageError) as caught:
            run_stage("tone", run_dir, NEWS, _ok_body([]), clock=_clock)
    finally:
        reader.close()
    assert caught.value.field == "collect" and "stage collect" in caught.value.message
