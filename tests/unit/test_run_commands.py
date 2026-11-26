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
from tracehound.runs import graph_path, read_manifest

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
    assert config.name == "demo" and config.adapter == "fake" and config.sources == ("alpha",)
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
    (model / "claims" / "c-0002").mkdir(parents=True)
    (model / "claims" / "c-0002" / "response.txt").write_text("r", encoding="utf-8")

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
