"""Merging claims that state the same thing after naming (spec more-adapters, Requirement 12)."""

from __future__ import annotations

import json

import pytest

from tracehound.analyse.claims import GROUPS_FILE, MERGES_FILE, claim_key
from tracehound.cli import main
from tracehound.errors import ExitCode
from tracehound.model.provider import FakeProvider, quoted_items
from tests.fakes.adapter import FakeRecord
from tests.unit.analyse.test_claims import PROFILE_TOML, filler, graph, run_props, use

PIER, CHAIR = "Board approved the pier", "Board chair resigned"
KEEP, GONE = claim_key(PIER), claim_key(CHAIR)

RECORDS = [
    FakeRecord("alpha", "https://alpha.test/n/1", "Harbour Board approves the new pier", "2025-03-02",
               f"The Harbour Board chair resigned after the vote. {filler('a')}."),
    FakeRecord("beta", "https://beta.test/n/1", "Harbour Board approves new pier plan", "2025-03-03",
               f"The Harbour Board chair resigned after the vote today. {filler('b')}."),
]


@pytest.fixture
def run(tmp_path, monkeypatch, capsys, fake_adapter):
    """A collected fake run whose two documents each carry two claims; returns (cli, run_dir)."""
    sources = tmp_path / "sources"
    sources.mkdir()
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    fake_adapter.load(RECORDS)
    runs = tmp_path / "runs"

    def cli(*argv):
        code = main(["--json", "--runs-dir", str(runs), *argv])
        return code, json.loads(capsys.readouterr().out)

    code, envelope = cli("init", "demo", "--adapter", "fake", "--topic", "t", "--subject", "Harbour Board",
                         "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha,beta")
    assert code == ExitCode.OK, envelope["errors"]
    assert cli("collect", "demo", "--offline")[0] == ExitCode.OK
    return cli, runs / "demo"


def answers(merge):
    """Names groups by their sentences; answers the merge request with ``merge``."""
    def answer(req):
        if req.request_id.startswith("claims-merge-"):
            return merge
        return json.dumps({"claims": [{"group_id": i["group_id"], "is_claim": True,
                                       "label": CHAIR if "chair" in " ".join(i["sentences"]) else PIER}
                                      for i in quoted_items(req.user)]})
    return answer


def claim_nodes(run_dir):
    return sorted(n["key"] for n in graph(run_dir)[0] if n["label"] == "Claim")


def test_merge_moves_carries_and_repoints_groups_and_rerun_is_idempotent(run, monkeypatch):
    """A valid merge answer moves CARRIES to the kept claim with sentence indexes unioned, removes the merged
    Claim, points its groups at the kept key and records the merge; a rerun asks nothing and changes nothing
    (Requirements 12.1-12.3)."""
    cli, run_dir = run
    fake = use(monkeypatch, FakeProvider(answers(json.dumps({"merge": [{"keep": KEEP, "keys": [KEEP, GONE]}]}))))
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK, envelope
    assert [c.request_id.split("-h")[0] for c in fake.calls] == ["claims-g0001-0001", "claims-merge-g0001"]
    listed = quoted_items(fake.calls[1].user)
    assert sorted((i["key"], i["label"], i["documents"]) for i in listed) == sorted(
        [(KEEP, PIER, "2"), (GONE, CHAIR, "2")])
    assert claim_nodes(run_dir) == [KEEP]
    carriers = graph(run_dir)[2]
    assert [(c["claim"], c["label"], c["sentence_indexes"]) for c in carriers] == [(KEEP, PIER, [0, 1])] * 2
    groups = json.loads((run_dir / GROUPS_FILE).read_text(encoding="utf-8"))["groups"]
    assert {g["claim_key"] for g in groups} == {KEEP}
    merges = json.loads((run_dir / MERGES_FILE).read_text(encoding="utf-8"))
    assert merges["merges"][0]["merged"] == [{"key": GONE, "label": CHAIR}]
    assert envelope["result"]["claims_merged"] == 1

    before = graph(run_dir)
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK and len(fake.calls) == 2 and envelope["result"]["requests"] == 0
    assert graph(run_dir) == before


@pytest.mark.parametrize("answer", [
    "not json",
    json.dumps({"merge": [{"keep": "c-000000000000", "keys": [GONE]}]}),
    json.dumps({"merge": [{"keep": KEEP, "keys": [GONE]}, {"keep": GONE, "keys": []}]}),
])
def test_invalid_merge_answer_is_retried_then_left_unmerged(run, monkeypatch, answer):
    """Invalid JSON, an unknown key or a key in two sets is asked again once, then the claims stay unmerged and
    the failure is counted as a failed claims batch (Requirement 12.4)."""
    cli, run_dir = run
    fake = use(monkeypatch, FakeProvider(answers(answer)))
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.PARTIAL, envelope
    assert len(fake.calls) == 3 and fake.calls[2].attempt == 2
    assert envelope["result"]["merge_failed"] is True
    assert claim_nodes(run_dir) == sorted([KEEP, GONE])
    assert run_props(run_dir)["claims_failed_batches"] == 1
    assert not (run_dir / MERGES_FILE).exists()


def test_merge_off_sends_no_request(run, monkeypatch):
    """With ``[claims] merge = false`` no merge request is made (Requirement 12.5)."""
    cli, run_dir = run
    with (run_dir / "run.toml").open("a", encoding="utf-8") as f:
        f.write("\n[claims]\nmerge = false\n")
    fake = use(monkeypatch, FakeProvider(answers('{"merge": []}')))
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK, envelope
    assert len(fake.calls) == 1 and claim_nodes(run_dir) == sorted([KEEP, GONE])
    assert not any(p.name.startswith("claims-merge-") for p in (run_dir / "model" / "claims").iterdir())
