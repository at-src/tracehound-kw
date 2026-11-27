"""``update``: generations, snapshots and an update with nothing new (Requirements 32.1, 32.6, 32.7, 32.9, 32.10,
design Properties 30 and 31)."""

from __future__ import annotations

import json

import pytest

from tests.integration.test_pipeline_fake import PROFILE_TOML, RECORDS, STATEMENT_CONFIG, stub  # noqa: F401
from tracehound.cli import main
from tracehound.errors import ExitCode, UsageError
from tracehound.graph.interface import open_store
from tracehound.runs import begin_generation, current_generation, graph_path, read_manifest, snapshot_path

FIGURES = ("claim_reach", "first_reporter", "pagerank_scores", "documents_list")


@pytest.fixture
def finished(tmp_path, monkeypatch, capsys, stub):  # noqa: F811
    sources = tmp_path / "sources"
    sources.mkdir()
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    (tmp_path / "base.toml").write_text(STATEMENT_CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    stub.load(RECORDS)
    runs = tmp_path / "runs"

    def cli(*argv: str, expect: int = ExitCode.OK) -> dict:
        code = main(["--json", "--runs-dir", str(runs), *argv])
        envelope = json.loads(capsys.readouterr().out)
        assert code == expect, (argv, envelope)
        return envelope

    cli("init", "demo", "--from-config", str(tmp_path / "base.toml"), "--adapter", "fake", "--topic", "t",
        "--subject", "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha,beta")
    cli("run", "demo", "--offline")
    return runs / "demo", cli


def _figures(path):
    store = open_store(path, read_only=True)
    try:
        out = {}
        for name in FIGURES:
            try:
                out[name] = store.read(name, {"limit": 1000})
            except Exception:  # noqa: BLE001 - a query without $limit
                out[name] = store.read(name)
        return out
    finally:
        store.close()


def _ids(path):
    store = open_store(path, read_only=True)
    try:
        return [(r["id"], r["canonical_url"]) for r in store.read("document_keys")]
    finally:
        store.close()


def test_update_with_nothing_new_keeps_figures_and_documents(finished):
    """Requirements 32.6, 32.7, 32.9: generation 2 with a snapshot of generation 1, no new documents,
    and every figure and document id as before."""
    run_dir, cli = finished
    before, ids = _figures(graph_path(run_dir)), _ids(graph_path(run_dir))
    result = cli("update", "demo", "--offline")["result"]
    assert result["generation"] == 2 and result["new_documents"] == 0 and not result["continued"]
    snap = snapshot_path(run_dir, 1)
    assert snap.is_file() and (snap.parent / "manifest.json").is_file()
    assert _figures(snap) == before
    assert _figures(graph_path(run_dir)) == before
    assert _ids(graph_path(run_dir)) == ids
    gen = current_generation(run_dir)
    assert gen.number == 2 and gen.finished
    assert read_manifest(run_dir)["generation"] == 2


def test_update_refusals_write_nothing(finished):
    """Requirements 32.3, 32.10: an earlier --end is USAGE and a held store is LOCKED, with no new generation."""
    run_dir, cli = finished
    cli("update", "demo", "--end", "2025-03-10", expect=ExitCode.USAGE)
    held = open_store(graph_path(run_dir))
    try:
        cli("update", "demo", "--offline", expect=ExitCode.LOCKED)
    finally:
        held.close()
    assert current_generation(run_dir).number == 1
    assert not snapshot_path(run_dir, 1).parent.exists()


def test_begin_generation_refuses_an_unfinished_generation(finished):
    """Requirement 32.11: a generation with a pending stage cannot be followed by a new one."""
    run_dir, cli = finished
    manifest = read_manifest(run_dir)
    del manifest["generations"]["1"]["stages"]["report"]
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(UsageError):
        begin_generation(run_dir, None, graph_path(run_dir))

def test_update_with_new_documents_equals_a_full_run(tmp_path, monkeypatch, capsys, stub):  # noqa: F811
    """Requirements 32.6, 32.12 (design Properties 31 and 38): a run extended by update keeps its first documents
    and gives the same figures as one run over all the documents."""
    sources = tmp_path / "sources"
    sources.mkdir()
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    (tmp_path / "base.toml").write_text(STATEMENT_CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"

    def cli(*argv: str) -> dict:
        code = main(["--json", "--runs-dir", str(runs), *argv])
        envelope = json.loads(capsys.readouterr().out)
        assert code == ExitCode.OK, (argv, envelope)
        return envelope["result"]

    def init(name: str) -> None:
        cli("init", name, "--from-config", str(tmp_path / "base.toml"), "--adapter", "fake", "--topic", "t",
            "--subject", "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha,beta")

    stub.load(RECORDS[:1])
    init("grown")
    cli("run", "grown", "--offline")
    first = _ids(graph_path(runs / "grown"))
    stub.load(RECORDS)
    assert cli("update", "grown", "--offline")["new_documents"] == 1
    init("full")
    cli("run", "full", "--offline")
    grown, full = graph_path(runs / "grown"), graph_path(runs / "full")
    assert set(first) <= set(_ids(grown))
    assert _ids(grown) == _ids(full)
    assert _figures(grown) == _figures(full)

def test_known_from_graph_retries_only_transient_failures():
    """Requirements 8.6, 32.2: timeouts, network errors, budget answers and HTTP errors are retried; access
    controls are not."""
    from tracehound.collect.run import known_from_graph  # noqa: PLC0415

    class Store:
        def read(self, name):  # noqa: ANN001, ANN201, ARG002
            return [{"id": f"d{i}", "canonical_url": f"https://x.test/{i}", "copy_urls": [], "status": "unreadable",
                     "reason": reason} for i, reason in enumerate(["timeout", "http_error", "robots", "paywall",
                                                                  "budget", "login"])]

    known = known_from_graph(Store())
    assert known.retry_ids == {"d0", "d1", "d4"} and len(known.ids) == 6


def test_transient_cache_entries_are_fetched_again_in_a_later_generation(tmp_path):
    """Requirement 32.2: a cached timeout from generation 1 is requested again in generation 2."""
    from tracehound.collect import fetch  # noqa: PLC0415
    from tracehound.config import CollectSettings  # noqa: PLC0415

    calls = []

    class Transport:
        def get(self, url, **kw):  # noqa: ANN001, ANN003, ANN201
            calls.append(url)
            if url.endswith("robots.txt"):
                return fetch.TransportResponse(404, {}, b"", url, False, 0)
            if len(calls) <= 2:
                raise fetch.TransportTimeout("slow")
            return fetch.TransportResponse(200, {"content-type": "text/html"}, b"ok", url, False, 0)

    class Clock:
        def now(self):  # noqa: ANN201
            return 0.0

        def sleep(self, s):  # noqa: ANN001, ANN201, ARG002
            pass

    settings = CollectSettings(max_retries=0)
    first = fetch.Fetcher(settings, tmp_path, 1, transport=Transport(), clock=Clock())
    assert first.fetch("https://x.test/a", kind="page").outcome == "timeout"
    assert first.fetch("https://x.test/a", kind="page").outcome == "timeout"      # same generation: cached
    second = fetch.Fetcher(settings, tmp_path, 2, transport=Transport(), clock=Clock())
    assert second.fetch("https://x.test/a", kind="page").outcome == "ok"