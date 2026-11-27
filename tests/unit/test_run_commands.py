"""Unit tests for the run-folder subcommands ``init``, ``status`` and ``query`` (runs.py).

Every test works in a temporary folder with the fake adapter registered alone;
source profiles are read from ``./sources`` in that folder, as the CLI does.
"""

from __future__ import annotations

import json

import pytest

from tracehound.analyse.registry import ANALYSES
from tracehound.cli import main
from tracehound.config import load_run_config
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path, read_manifest, record_stage, write_manifest

PROFILE = """\
key = "{key}"
name = "{name}"
adapter = "{adapter}"
kind = "desk"
domains = ["{key}.test"]

[access]
status = "open"
"""

INIT = ["init", "demo", "--adapter", "fake", "--topic", "Coverage of the Harbour Board vote",
        "--subject", "Harbour Board", "--alias", "the Board", "--start", "2025-03-01", "--end", "2025-03-31",
        "--sources", "alpha"]


@pytest.fixture
def workspace(tmp_path, monkeypatch, fake_adapter):
    """A working folder with ``sources/alpha.toml`` for the fake adapter; returns the runs folder."""
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "alpha.toml").write_text(PROFILE.format(key="alpha", name="Alpha Desk", adapter="fake"),
                                        encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "runs"


def _cli(capsys, runs, *argv):
    code = main(["--json", "--runs-dir", str(runs), *argv])
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["exit_code"] == code
    return code, envelope


def _init(capsys, runs, *extra):
    code, envelope = _cli(capsys, runs, *INIT, *extra)
    assert code == ExitCode.OK, envelope["errors"]
    return envelope


def test_init_writes_folder_config_graph_run_node_and_manifest(workspace, capsys):
    """init creates the run folder, run.toml, the graph with its schema, the generation 1 Run node
    and manifest.json, and exits OK (Requirements 2.1, 4.7)."""
    envelope = _init(capsys, workspace)
    run_dir = workspace / "demo"

    assert envelope["run"] == "demo" and envelope["generation"] == 1
    assert envelope["result"]["run_id"] == "demo-g0001"
    config = load_run_config(run_dir / "run.toml")
    assert config.name == "demo" and config.adapter == "fake" and config.sources.include == ("alpha",)
    assert config.sources.dir == workspace.parent / "sources"
    assert config.subject.aliases == ("the Board",)

    store = open_store(graph_path(run_dir), read_only=True)
    try:
        run = store.read("run_info")
        counts = {r["label"]: r["count"] for r in store.read("node_counts")}
    finally:
        store.close()
    assert counts == {"Run": 1}
    node = run[0]
    assert node["id"] == "demo-g0001" and node["generation"] == 1 and node["domain"] == "fake"
    assert node["subject"] == "Harbour Board" and node["window_start"] == "2025-03-01"
    assert node["event_date"] is None and node["analyses_ran"] == [] and node["created_at"].endswith("Z")

    manifest = read_manifest(run_dir)
    assert manifest["adapter"] == "fake"
    entry = manifest["generations"]["1"]
    assert entry["stages"]["init"]["status"] == "ok"
    assert entry["fetch_policy"] == {"archive_fallback": False}


def _catalogue(store):
    # The Relate store's own connection, as in test_graph_store: the catalogue has no saved query.
    conn = store._connection()  # noqa: SLF001
    return (sorted(r["name"] for r in conn.execute("SHOW CONSTRAINTS")),
            sorted(r["name"] for r in conn.execute("SHOW INDEXES")))


def test_init_applies_the_schema(workspace, capsys, tmp_path):
    """The graph created by init has every constraint and index that ensure_schema creates (Requirements 2.1, 3.10)."""
    _init(capsys, workspace)
    reference = open_store(tmp_path / "reference.rl")
    try:
        reference.ensure_schema()
        expected = _catalogue(reference)
    finally:
        reference.close()

    store = open_store(graph_path(workspace / "demo"), read_only=True)
    try:
        assert _catalogue(store) == expected
    finally:
        store.close()
    assert expected[0] and expected[1]


def test_init_from_config_with_archive_fallback(workspace, capsys, tmp_path):
    """init --from-config writes the file's configuration, and --archive-fallback is written into
    [collect] and recorded in the manifest (Requirement 2.1)."""
    config_file = tmp_path / "demo.toml"
    config_file.write_text("""\
[run]
name = "demo"
adapter = "fake"
topic = "Coverage of the Harbour Board vote"

[subject]
name = "Harbour Board"

[window]
start = 2025-03-01
end = 2025-03-31

[sources]
include = ["alpha"]
""", encoding="utf-8")
    code, envelope = _cli(capsys, workspace, "init", "demo", "--from-config", str(config_file), "--archive-fallback")

    assert code == ExitCode.OK, envelope["errors"]
    config = load_run_config(workspace / "demo" / "run.toml")
    assert config.collect.archive_fallback is True and config.topic == "Coverage of the Harbour Board vote"
    assert read_manifest(workspace / "demo")["generations"]["1"]["fetch_policy"] == {"archive_fallback": True}


@pytest.mark.parametrize(("extra", "field"), [
    (["--start", "2025-04-01"], "window.start"),
    (["--start", "first of March"], "window.start"),
    (["--sources", "missing"], "sources.include"),
])
def test_rejected_configuration_writes_nothing(workspace, capsys, extra, field):
    """A rejected configuration exits USAGE naming the field and creates no run folder (Requirements 1.6, 2.14, 2.15)."""
    code, envelope = _cli(capsys, workspace, *INIT, *extra)

    assert code == ExitCode.USAGE
    assert field in envelope["errors"][0]["message"]
    assert not (workspace / "demo").exists()


def test_profile_for_another_adapter_is_refused(workspace, capsys):
    """An included profile whose adapter differs from run.adapter is refused with USAGE naming the
    profile and both adapters, and nothing is written (Requirements 2.6, 2.15)."""
    (workspace.parent / "sources" / "beta.toml").write_text(
        PROFILE.format(key="beta", name="Beta Desk", adapter="news"), encoding="utf-8")

    code, envelope = _cli(capsys, workspace, *INIT, "--sources", "beta")

    assert code == ExitCode.USAGE
    message = envelope["errors"][0]["message"]
    assert "'beta'" in message and "'news'" in message and "'fake'" in message
    assert not (workspace / "demo").exists()


def test_unknown_adapter_lists_registered_adapters(workspace, capsys):
    """An unknown run.adapter exits USAGE naming it and listing the registered adapters,
    and leaves no run folder (Requirement 5.9)."""
    argv = [a if a != "fake" else "blogs" for a in INIT]

    code, envelope = _cli(capsys, workspace, *argv)

    assert code == ExitCode.USAGE
    message = envelope["errors"][0]["message"]
    assert "'blogs'" in message and "registered adapters: fake" in message
    assert not (workspace / "demo").exists()


def test_init_refuses_an_existing_run(workspace, capsys):
    """init on an existing run exits USAGE and leaves the run folder unchanged (Requirement 2.15)."""
    _init(capsys, workspace)
    before = (workspace / "demo" / "run.toml").read_bytes()

    code, _ = _cli(capsys, workspace, *INIT, "--topic", "Another topic")

    assert code == ExitCode.USAGE
    assert (workspace / "demo" / "run.toml").read_bytes() == before


def test_status_json_fields(workspace, capsys):
    """status prints the generation, each stage's status, node counts, pending model requests
    and the analyses that apply to the adapter (Requirement 1.11)."""
    _init(capsys, workspace)
    model = workspace / "demo" / "model"
    (model / "claims" / "c-0001").mkdir(parents=True)
    (model / "claims" / "c-0001" / "prompt.txt").write_text("p", encoding="utf-8")
    (model / "claims" / "c-0001" / "meta.json").write_text('{"status": "pending"}', encoding="utf-8")
    (model / "claims" / "c-0002").mkdir(parents=True)
    (model / "claims" / "c-0002" / "response.txt").write_text("r", encoding="utf-8")
    # A failed HTTP call leaves no response.txt but is not awaiting an answer.
    (model / "claims" / "c-0003").mkdir(parents=True)
    (model / "claims" / "c-0003" / "meta.json").write_text('{"status": "failed"}', encoding="utf-8")

    code, envelope = _cli(capsys, workspace, "status", "demo")

    assert code == ExitCode.OK
    assert envelope["run"] == "demo" and envelope["generation"] == 1
    result = envelope["result"]
    assert result["generation"] == 1 and result["adapter"] == "fake"
    assert result["stages"]["init"] == "ok" and result["stages"]["collect"] == "not_run"
    assert result["counts"] == {"Source": 0, "Run": 1, "Document": 0, "Claim": 0, "Statement": 0}
    assert result["pending_model_requests"] == 1
    assert result["pending"] == [{"stage": "claims", "request_id": "c-0001"}]
    fake_names = {"citations", "claims", "resolution", "rank", "timeline", "findings"}
    assert result["analyses_apply"] == [s.name for s in ANALYSES if s.name in fake_names]
    tone = next(a for a in result["analyses"] if a["name"] == "tone")
    assert tone["applies"] is False and "fake" in tone["reason"]


def test_status_of_missing_run_is_usage(workspace, capsys):
    """status on a run that does not exist exits USAGE (Requirement 1.6)."""
    code, _ = _cli(capsys, workspace, "status", "nowhere")
    assert code == ExitCode.USAGE


def test_query_with_param_and_limit(workspace, capsys):
    """query runs a named read query with --param values and prints at most --limit rows (Requirement 1.9)."""
    _init(capsys, workspace)

    code, envelope = _cli(capsys, workspace, "query", "demo", "document_by_url",
                          "--param", "url=https://alpha.test/notes/1")
    assert code == ExitCode.OK
    assert envelope["result"]["rows"] == [] and envelope["result"]["params"] == {"url": "https://alpha.test/notes/1"}

    code, envelope = _cli(capsys, workspace, "query", "demo", "run_info")
    assert code == ExitCode.OK and envelope["generation"] == 1
    assert [r["id"] for r in envelope["result"]["rows"]] == ["demo-g0001"]

    code, envelope = _cli(capsys, workspace, "query", "demo", "runs_list", "--limit", "0")
    assert code == ExitCode.OK
    assert envelope["result"]["rows"] == [] and envelope["result"]["row_count"] == 1
    assert envelope["result"]["limited"] is True


@pytest.mark.parametrize(("argv", "named"), [
    (["no_such_query"], "no_such_query"),
    (["upsert_run", "--param", "id=x", "--param", "props={}"], "write query"),
    (["document_by_url"], "$url"),
    (["run_info", "--param", "oops"], "key=value"),
])
def test_query_usage_errors(workspace, capsys, argv, named):
    """An unknown query name, a write query, wrong parameters or a malformed --param exit USAGE
    and name the problem, leaving the graph unchanged (Requirements 1.16, 3.17)."""
    _init(capsys, workspace)
    before = graph_path(workspace / "demo").read_bytes()

    code, envelope = _cli(capsys, workspace, "query", "demo", *argv)

    assert code == ExitCode.USAGE
    assert named in envelope["errors"][0]["message"]
    assert graph_path(workspace / "demo").read_bytes() == before


# --- stages through the CLI on a real run folder ------------------------------


def _stage_command(stage, calls):
    """A test-only subcommand that runs ``stage`` through the shared runner with the run's own adapter.

    The real stage subcommands come later; this one has the same shape: it looks up the adapter
    named in the manifest and hands a body to ``run_stage``.
    """
    from pathlib import Path  # noqa: PLC0415

    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.cli import Command  # noqa: PLC0415
    from tracehound.runs import StageOutcome, run_stage  # noqa: PLC0415

    def body(ctx):
        calls.append(ctx)
        return StageOutcome(result={"written": 0})

    def handler(args, ctx):
        run_dir = Path(ctx.runs_dir) / args.run
        return run_stage(stage, run_dir, get_adapter(read_manifest(run_dir)["adapter"]), body)

    return Command(name=stage, help=f"test {stage}", configure=lambda p: p.add_argument("run"), handler=handler)


def _with_stages(*commands):
    from tracehound.cli import registered_commands  # noqa: PLC0415

    return registered_commands() | {c.name: c for c in commands}


def _stage_cli(capsys, runs, commands, *argv):
    code = main(["--json", "--runs-dir", str(runs), *argv], commands=commands)
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["exit_code"] == code
    return code, envelope


def _graph_without_run(run_dir):
    nodes, rels = _graph_with_run(run_dir)
    return [n for n in nodes if n["label"] != "Run"], rels


def _graph_with_run(run_dir):
    """Every node and relationship with its properties (content, not file bytes: opening a store
    for writing updates its file header without changing data)."""
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        return store.read("graph_nodes"), store.read("graph_relationships")
    finally:
        store.close()


def test_stage_out_of_order_on_an_initialised_run(workspace, capsys):
    """A stage run before its prerequisite on a run made by init exits USAGE naming the missing
    stage, does not run, and leaves manifest.json and the graph unchanged (Requirement 1.7)."""
    _init(capsys, workspace)
    run_dir = workspace / "demo"
    manifest_before = (run_dir / "manifest.json").read_bytes()
    graph_before = _graph_with_run(run_dir)
    calls = []

    code, envelope = _stage_cli(capsys, workspace, _with_stages(_stage_command("rank", calls)), "rank", "demo")

    assert code == ExitCode.USAGE and calls == []
    error = envelope["errors"][0]
    assert error["code"] == "usage.stage_order" and "stage cite" in error["message"]
    assert envelope["run"] == "demo"
    assert (run_dir / "manifest.json").read_bytes() == manifest_before
    assert _graph_with_run(run_dir) == graph_before


def test_skipped_stage_end_to_end_with_the_fake_adapter(workspace, capsys, fake_adapter):
    """With the fake adapter, tone does not apply: the tone stage exits OK with skipped: true and the
    reason, records the stage as skipped in manifest.json and the reason in analyses_skipped on the
    Run node, changes nothing else in the graph, and status then shows it (Requirements 1.11, 1.15,
    6.2, 6.3, 6.6)."""
    _init(capsys, workspace)
    run_dir = workspace / "demo"
    collect_calls, tone_calls = [], []
    commands = _with_stages(_stage_command("collect", collect_calls), _stage_command("tone", tone_calls))
    reason = "tone applies to files, news and posts; this run uses fake"

    code, _ = _stage_cli(capsys, workspace, commands, "collect", "demo")
    assert code == ExitCode.OK and len(collect_calls) == 1 and collect_calls[0].adapter is fake_adapter
    graph_before = _graph_without_run(run_dir)

    code, envelope = _stage_cli(capsys, workspace, commands, "tone", "demo")

    assert code == ExitCode.OK and envelope["ok"] is True and tone_calls == []
    assert envelope["run"] == "demo" and envelope["generation"] == 1
    assert envelope["result"] == {"stage": "tone", "skipped": True, "reason": reason, "analyses": ["tone"]}
    record = read_manifest(run_dir)["generations"]["1"]["stages"]["tone"]
    assert record["status"] == "skipped" and record["exit_code"] == 0 and record["reason"] == reason
    assert record["skipped_analyses"] == {"tone": reason}
    assert _graph_without_run(run_dir) == graph_before

    code, envelope = _cli(capsys, workspace, "status", "demo")
    assert code == ExitCode.OK
    result = envelope["result"]
    assert result["stages"]["tone"] == "skipped" and result["stages"]["collect"] == "ok"
    assert result["analyses_skipped"] == {"tone": reason} and result["analyses_ran"] == []


def test_skipped_stage_plain_text_names_the_reason(workspace, capsys):
    """Without --json a skipped stage prints one line with the stage and the reason (Requirement 1.15)."""
    _init(capsys, workspace)
    commands = _with_stages(_stage_command("collect", []), _stage_command("language", []))
    _stage_cli(capsys, workspace, commands, "collect", "demo")
    manifest = read_manifest(workspace / "demo")
    record_stage(manifest, 1, "claims", status="ok", exit_code=0, started_at="2025-04-01T00:00:00Z",
                 finished_at="2025-04-01T00:00:00Z")
    write_manifest(workspace / "demo", manifest)

    code = main(["--runs-dir", str(workspace), "language", "demo"], commands=commands)

    out = capsys.readouterr().out
    assert code == ExitCode.OK
    assert out == "language: skipped: language applies to files, news and posts; this run uses fake\n"


# --- status and query: plain text and a held graph -----------------------------


def test_status_plain_text(workspace, capsys):
    """Without --json status prints the generation, adapter, stages, node counts, pending requests and
    the analyses that apply, one item per line (Requirement 1.11)."""
    _init(capsys, workspace)

    code = main(["--runs-dir", str(workspace), "status", "demo"])

    lines = capsys.readouterr().out.splitlines()
    assert code == ExitCode.OK
    assert lines[0] == "run demo, generation 1, adapter fake (fake)"
    assert lines[1].startswith("stages: init ok, collect not_run")
    assert lines[2] == "nodes: Source 0, Run 1, Document 0, Claim 0, Statement 0"
    assert lines[3] == "pending model requests: 0"
    assert lines[4] == "analyses that apply: citations, claims, resolution, rank, timeline, findings"


def test_query_plain_text_prints_one_json_row_per_line(workspace, capsys):
    """Without --json query prints each row as one JSON line, at most --limit rows (Requirement 1.9)."""
    _init(capsys, workspace)

    code = main(["--runs-dir", str(workspace), "query", "demo", "run_info"])
    lines = capsys.readouterr().out.splitlines()
    assert code == ExitCode.OK and len(lines) == 1
    assert json.loads(lines[0])["id"] == "demo-g0001"

    code = main(["--runs-dir", str(workspace), "query", "demo", "run_info", "--limit", "0"])
    assert code == ExitCode.OK and capsys.readouterr().out == ""


@pytest.mark.parametrize("argv", [["status", "demo"], ["query", "demo", "run_info"]])
def test_status_and_query_on_a_held_graph_exit_locked(workspace, capsys, argv):
    """status and query on a graph held by another connection exit LOCKED with store.locked under
    --json, name the run, and leave the run folder unchanged (Requirements 1.9, 1.11, 1.17)."""
    _init(capsys, workspace)
    run_dir = workspace / "demo"
    manifest_before = (run_dir / "manifest.json").read_bytes()
    holder = open_store(graph_path(run_dir))
    try:
        code, envelope = _cli(capsys, workspace, *argv)
    finally:
        holder.close()

    assert code == ExitCode.LOCKED and envelope["ok"] is False
    assert envelope["run"] == "demo" and envelope["errors"][0]["code"] == "store.locked"
    assert envelope["result"] == {}
    assert (run_dir / "manifest.json").read_bytes() == manifest_before


# --- the profiles folder: --sources-dir and [sources] dir ----------------------------------


def _other_profiles(tmp_path, name="other"):
    """A second profiles folder holding ``gamma.toml`` for the fake adapter."""
    folder = tmp_path / name
    folder.mkdir()
    (folder / "gamma.toml").write_text(PROFILE.format(key="gamma", name="Gamma Desk", adapter="fake"),
                                       encoding="utf-8")
    return folder


def test_init_reads_profiles_from_sources_dir_and_records_it(workspace, capsys, tmp_path):
    """--sources-dir names the profiles folder init checks, and init writes its absolute path to
    run.toml as [sources] dir; ./sources is not read (Requirements 1.1, 2.16)."""
    _other_profiles(tmp_path)
    argv = [a if a != "alpha" else "gamma" for a in INIT]

    code, envelope = _cli(capsys, workspace, "--sources-dir", "other", *argv)

    assert code == ExitCode.OK, envelope["errors"]
    config = load_run_config(workspace / "demo" / "run.toml")
    assert config.sources.include == ("gamma",) and config.sources.dir == tmp_path / "other"
    assert f"dir = {json.dumps(str(tmp_path / 'other'))}" in (workspace / "demo" / "run.toml").read_text("utf-8")


def test_sources_dir_in_a_config_file_wins_over_the_option(workspace, capsys, tmp_path):
    """A [sources] dir in the --from-config file wins over --sources-dir, and a relative value is read
    from the file's folder (Requirement 2.16)."""
    configs = tmp_path / "configs"
    configs.mkdir()
    _other_profiles(configs, "profiles")
    config_file = configs / "demo.toml"
    config_file.write_text("""\
[run]
name = "demo"
adapter = "fake"
topic = "Coverage of the Harbour Board vote"

[subject]
name = "Harbour Board"

[window]
start = 2025-03-01
end = 2025-03-31

[sources]
include = ["gamma"]
dir = "profiles"
""", encoding="utf-8")

    code, envelope = _cli(capsys, workspace, "--sources-dir", "sources", "init", "demo",
                          "--from-config", str(config_file))

    assert code == ExitCode.OK, envelope["errors"]
    assert load_run_config(workspace / "demo" / "run.toml").sources.dir == configs / "profiles"


@pytest.mark.parametrize("make", ["missing", "file"])
def test_init_with_a_missing_profiles_folder_writes_nothing(workspace, capsys, tmp_path, make):
    """--sources-dir naming no folder exits USAGE naming the folder, and no run folder is created
    (Requirement 2.18)."""
    if make == "file":
        (tmp_path / "nofolder").write_text("x", encoding="utf-8")

    code, envelope = _cli(capsys, workspace, "--sources-dir", "nofolder", *INIT)

    assert code == ExitCode.USAGE
    assert str(tmp_path / "nofolder") in envelope["errors"][0]["message"]
    assert not (workspace / "demo").exists()


def _profiles_stage(calls):
    """A test-only collect subcommand whose body reads profiles through the shared runner."""
    from pathlib import Path  # noqa: PLC0415

    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.cli import Command  # noqa: PLC0415
    from tracehound.profiles import load_profiles  # noqa: PLC0415
    from tracehound.runs import StageOutcome, run_stage  # noqa: PLC0415

    def body(ctx):
        calls.append(ctx.sources_dir)
        return StageOutcome(result={"profiles": sorted(load_profiles(ctx.sources_dir))})

    def handler(args, ctx):
        run_dir = Path(ctx.runs_dir) / args.run
        return run_stage("collect", run_dir, get_adapter(read_manifest(run_dir)["adapter"]), body,
                         reads_profiles=True)

    return Command(name="collect", help="test collect", configure=lambda p: p.add_argument("run"), handler=handler)


def test_later_stages_read_profiles_from_the_recorded_folder(workspace, capsys, tmp_path, monkeypatch):
    """A stage reads profiles only from the run's [sources] dir, whatever the working folder or
    --sources-dir value (Requirement 2.17)."""
    _init(capsys, workspace)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _other_profiles(elsewhere, "sources")
    monkeypatch.chdir(elsewhere)
    calls = []

    code, envelope = _stage_cli(capsys, workspace, _with_stages(_profiles_stage(calls)),
                                "--sources-dir", "sources", "collect", "demo")

    assert code == ExitCode.OK, envelope["errors"]
    assert calls == [tmp_path / "sources"]
    assert envelope["result"]["profiles"] == ["alpha"]


def test_stage_with_a_removed_profiles_folder_changes_nothing(workspace, capsys, tmp_path):
    """When the recorded profiles folder no longer exists, a stage that reads profiles exits USAGE
    naming the folder and leaves manifest.json and the graph unchanged (Requirement 2.18)."""
    _init(capsys, workspace)
    run_dir = workspace / "demo"
    import shutil  # noqa: PLC0415

    shutil.rmtree(tmp_path / "sources")
    manifest_before = (run_dir / "manifest.json").read_bytes()
    graph_before = _graph_with_run(run_dir)
    calls = []

    code, envelope = _stage_cli(capsys, workspace, _with_stages(_profiles_stage(calls)), "collect", "demo")

    assert code == ExitCode.USAGE and calls == []
    assert str(tmp_path / "sources") in envelope["errors"][0]["message"]
    assert (run_dir / "manifest.json").read_bytes() == manifest_before
    assert _graph_with_run(run_dir) == graph_before


def _run_records():
    from tests.fakes.adapter import FakeRecord  # noqa: PLC0415

    words = " ".join(f"w{i}" for i in range(80))
    return [FakeRecord("alpha", "https://alpha.test/n/1", "Harbour Board approves the pier", "2025-03-02",
                       f"The Harbour Board approved the pier. {words}.", summary="The board approved the pier."),
            FakeRecord("alpha", "https://alpha.test/n/2", "Harbour Board pier approved", "2025-03-03",
                       f"The Harbour Board approved the pier again. {words}.",
                       cites=("https://alpha.test/n/1",))]


def test_run_runs_every_stage_in_order(workspace, capsys, fake_adapter, tmp_path):
    """`tracehound run` runs collect to report in order through each stage's handler, passes --offline to
    collect and continues past skipped stages (task 6.21)."""
    from tracehound.runs import PIPELINE  # noqa: PLC0415

    fake_adapter.load(_run_records())
    (tmp_path / "base.toml").write_text('[model]\nprovider = "fake"\n', encoding="utf-8")
    _init(capsys, workspace, "--from-config", str(tmp_path / "base.toml"))
    got, envelope = _cli(capsys, workspace, "run", "demo", "--offline")
    assert got == ExitCode.OK, envelope
    result = envelope["result"]
    assert [s["stage"] for s in result["stages"]] == list(PIPELINE)
    assert result["stopped_at"] is None and result["not_run"] == []
    statuses = {s["stage"]: s["status"] for s in result["stages"]}
    assert statuses["tone"] == statuses["language"] == "skipped"   # they do not apply to the fake adapter
    assert set(statuses.values()) == {"ok", "skipped"}
    manifest = read_manifest(workspace / "demo")["generations"]["1"]["stages"]
    assert all(manifest[s]["status"] in ("ok", "skipped") for s in PIPELINE)
    assert (workspace / "demo" / "report" / "index.html").is_file()
    # A second run resumes: every stage finished in this generation is listed and not run again.
    graph_before = graph_path(workspace / "demo").read_bytes()
    got, envelope = _cli(capsys, workspace, "run", "demo", "--offline")
    assert got == ExitCode.OK, envelope
    again = envelope["result"]["stages"]
    assert [s["stage"] for s in again] == list(PIPELINE) and all(s["already_finished"] for s in again)
    assert {s["stage"]: s["status"] for s in again} == statuses
    assert graph_path(workspace / "demo").read_bytes() == graph_before

    # cite run again by hand: every stage after it is older than cite, so `run` runs them all again.
    got, envelope = _cli(capsys, workspace, "cite", "demo")
    assert got == ExitCode.OK, envelope
    got, envelope = _cli(capsys, workspace, "run", "demo", "--offline")
    assert got == ExitCode.OK, envelope
    resumed = {s["stage"]: bool(s.get("already_finished")) for s in envelope["result"]["stages"]}
    assert resumed == {stage: stage in ("collect", "cite") for stage in PIPELINE}

    # A stage recorded as partial is run again, and so is every stage after it.
    manifest = read_manifest(workspace / "demo")
    manifest["generations"]["1"]["stages"]["claims"]["status"] = "partial"
    write_manifest(workspace / "demo", manifest)
    got, envelope = _cli(capsys, workspace, "run", "demo", "--offline")
    assert got == ExitCode.OK, envelope
    resumed = {s["stage"]: bool(s.get("already_finished")) for s in envelope["result"]["stages"]}
    assert resumed == {stage: stage in ("collect", "cite") for stage in PIPELINE}


@pytest.mark.parametrize("code", [ExitCode.AWAITING_MODEL, ExitCode.NOT_APPROVED, ExitCode.USAGE])
def test_run_stops_at_the_first_stage_that_does_not_finish(workspace, capsys, fake_adapter, tmp_path,
                                                           monkeypatch, code):
    """`run` stops at the first stage exiting AWAITING_MODEL, NOT_APPROVED or USAGE, returns that code, lists
    the stages not run, and passes --approve-model-calls to the model stages (task 6.21)."""
    from tracehound import cli  # noqa: PLC0415
    from tracehound.cli import CommandResult, registered_commands  # noqa: PLC0415
    from tracehound.runs import PIPELINE  # noqa: PLC0415

    fake_adapter.load(_run_records())
    _init(capsys, workspace)
    seen = {}
    claims = registered_commands()["claims"]

    def stopping(args, ctx):  # noqa: ANN001, ANN202
        seen["approve"] = args.approve_model_calls
        return CommandResult(result={"stage": "claims"}, exit_code=code, run="demo", generation=1)

    monkeypatch.setitem(cli._COMMANDS, "claims", replace_handler(claims, stopping))
    got, envelope = _cli(capsys, workspace, "run", "demo", "--offline", "--approve-model-calls")
    assert got == code and seen == {"approve": True}
    result = envelope["result"]
    assert [s["stage"] for s in result["stages"]] == ["collect", "cite", "claims"]
    assert result["stages"][-1] == {"stage": "claims", "exit_code": int(code), "status": code.name.lower()}
    assert result["stopped_at"] == "claims" and result["not_run"] == list(PIPELINE[3:])
    assert "resolve" not in read_manifest(workspace / "demo")["generations"]["1"]["stages"]


def replace_handler(command, handler):  # noqa: ANN001, ANN201
    from dataclasses import replace  # noqa: PLC0415

    return replace(command, handler=handler)


def test_run_stage_options():
    """Each stage gets only the run options it takes (task 6.21)."""
    import argparse  # noqa: PLC0415

    from tracehound.runs import stage_argv  # noqa: PLC0415

    args = argparse.Namespace(run="demo", offline=True, approve_model_calls=True, seed=["https://a.test/1"],
                              link_list="links.csv", archive_fallback=True)
    assert stage_argv("collect", args) == ["demo", "--offline", "--seed", "https://a.test/1", "--link-list",
                                           "links.csv", "--archive-fallback"]
    assert stage_argv("tone", args) == stage_argv("claims", args) == ["demo", "--approve-model-calls"]
    assert stage_argv("rank", args) == stage_argv("export", args) == ["demo"]


def test_run_stops_on_usage(workspace, capsys):
    """An unknown run is refused with USAGE before any stage runs (task 6.21)."""
    code, envelope = _cli(capsys, workspace, "run", "missing")
    assert code == ExitCode.USAGE and envelope["errors"]
