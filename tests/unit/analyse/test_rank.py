"""PageRank driver, sensitivity variants and the rank subcommand (Requirements 4.14, 19.1-19.9, 45.1-45.6)."""

from __future__ import annotations

import json

from tracehound.analyse.rank import PageRankResult, pagerank, pagerank_all
from tracehound.cli import main
from tracehound.collect.records import doc_id
from tracehound.collect.rows import document_row
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path, read_manifest
from tests.properties.test_property_13_pagerank_networkx import scores, temp_store
from tests.unit.analyse.test_citations import ALPHA1, BETA1, PROFILE_TOML, RECORDS

PR_KEYS = ("pagerank", "pagerank_d50", "pagerank_d95", "pagerank_unweighted", "pr_member", "pr", "pr_next", "pr_out")


def test_empty_graph_gives_no_scores():
    """A graph with no counted documents gives zero members, no scores and no agreement (Requirements 19.1,
    45.2)."""
    with temp_store() as store:
        assert pagerank(store) == PageRankResult(0, True, 0.0, 0)
        results, agreement, warnings = pagerank_all(store)
        assert scores(store) == {} and warnings == []
        assert all(r.node_count == 0 for r in results.values())
        assert all(a.n == 0 and a.spearman is None for a in agreement)


def test_single_node_and_non_members_have_no_score():
    """One counted document scores 1; documents that are neither counted nor cited by a counted document end
    with no PageRank property, including scores left from an earlier computation (Requirements 19.1, 19.4)."""
    edge = {"kind": "link", "count": 1, "resolution": "url", "evidence": None, "sentence_indexes": [],
            "later": False}
    with temp_store() as store:
        store.write("upsert_documents", [document_row(id=i, status=s, counted=c, generation=1)
                                         for i, s, c in [("a", "ok", True), ("x", "reference", False),
                                                         ("y", "reference", False)]])
        store.write("upsert_cites_doc", [edge | {"from_id": "x", "to_id": "y"},
                                         edge | {"from_id": "a", "to_id": "x"}])
        pagerank_all(store)
        assert set(scores(store)) == {"a", "x"}
        store.run("delete_cites_from", {"ids": ["a"]})
        result = pagerank(store)
        assert result.node_count == 1 and result.converged
        assert scores(store) == {"a": 1.0}
        props = {n["key"]: dict(n["properties"]) for n in store.read("graph_nodes")}
        assert not {"pagerank", "pr_member", "pr", "pr_next", "pr_out"} & set(props["x"])
        assert not set(PR_KEYS) & set(props["y"])


def _rank_run(tmp_path, monkeypatch, capsys, fake_adapter):
    sources = tmp_path / "sources"
    sources.mkdir()
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    fake_adapter.load(RECORDS)
    runs = tmp_path / "runs"

    def cli(*argv, as_json=True):
        code = main([*(["--json"] if as_json else []), "--runs-dir", str(runs), *argv])
        out = capsys.readouterr()
        return code, (json.loads(out.out) if as_json else out)

    code, envelope = cli("init", "demo", "--adapter", "fake", "--topic", "t", "--subject", "Harbour Board",
                         "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha,beta")
    assert code == ExitCode.OK, envelope["errors"]
    for stage in (("collect", "demo", "--offline"), ("cite", "demo")):
        code, envelope = cli(*stage)
        assert code == ExitCode.OK, envelope["errors"]
    return runs / "demo", cli


def _snapshot(run_dir):
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        return store.read("graph_nodes"), store.read("run_info")[0]
    finally:
        store.close()


def test_rank_subcommand_end_to_end_and_rerun(tmp_path, monkeypatch, capsys, fake_adapter):
    """`tracehound --json rank` after collect and cite writes every variant, the agreement and the Run record;
    running it again writes the same values (Requirements 4.14, 19.5-19.9, 45.1-45.6)."""
    run_dir, cli = _rank_run(tmp_path, monkeypatch, capsys, fake_adapter)
    code, envelope = cli("rank", "demo")
    assert code == ExitCode.OK, envelope["errors"]
    result = envelope["result"]
    assert envelope["warnings"] == []
    assert list(result["variants"]) == ["main", "d50", "d95", "unweighted"]
    assert all(v["converged"] for v in result["variants"].values())
    assert result["node_count"] == 4   # two stories and two cited sites
    assert len(result["agreement"]) == 6
    assert {s["key"] for s in result["top_sources"]} >= {"alpha", "beta"}
    nodes, run = _snapshot(run_dir)
    pr = {n["key"]: dict(n["properties"]).get("pagerank") for n in nodes}
    assert abs(sum(v for v in pr.values() if v is not None) - 1.0) < 1e-9
    assert pr[doc_id(ALPHA1)] and pr[doc_id(BETA1)]
    assert run["pagerank_converged"] is True and run["pagerank_iterations"] == result["variants"]["main"]["iterations"]
    assert set(json.loads(run["pagerank_variants"])) == {"main", "d50", "d95", "unweighted"}
    assert len(json.loads(run["pagerank_agreement"])) == 6
    assert read_manifest(run_dir)["generations"]["1"]["stages"]["rank"]["status"] == "ok"

    code, again = cli("rank", "demo")
    assert code == ExitCode.OK and again["result"] == result
    assert _snapshot(run_dir) == (nodes, run)


def test_rank_warns_when_not_converged(tmp_path, monkeypatch, capsys, fake_adapter):
    """With --iterations 1 every variant stops unconverged; each gets a warning on standard error and the Run
    node records the main variant as not converged (Requirements 19.6, 45.4)."""
    run_dir, cli = _rank_run(tmp_path, monkeypatch, capsys, fake_adapter)
    code, out = cli("rank", "demo", "--iterations", "1", as_json=False)
    assert code == ExitCode.OK
    lines = [line for line in out.err.splitlines() if "did not converge after 1 iterations" in line]
    assert [line.split("variant ")[1].split()[0] for line in lines] == ["main", "d50", "d95", "unweighted"]
    _, run = _snapshot(run_dir)
    assert run["pagerank_converged"] is False and run["pagerank_iterations"] == 1
