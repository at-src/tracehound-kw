"""The model stages end to end on a news-domain stub adapter: init, collect, cite, claims, resolve, tone, language
and rank through the CLI with the fake model provider (Requirements 4.10, 20.2, 22.1, 23.8, 24.1, 18.1, 26.1-26.6,
41.3-41.6).

The stub is the fake adapter under domain ``news``, allowing tone, language and
statements, whose citations are credits: a sentence that names another
source's profile name credits that source. Outlet beta repeats outlet alpha's
headline claim one day later and credits alpha, so the credit resolves to
alpha's document. One configured statement is matched by phrase in beta's
headline.
"""

from __future__ import annotations

import importlib.metadata
import json
import math
from dataclasses import dataclass

import pytest

from tests.fakes.adapter import FAKE_ANALYSES, FakeAdapter, FakeRecord
from tracehound.analyse import stats
from tracehound.cli import main
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path

pytestmark = pytest.mark.integration

PROFILE_TOML = """\
key = "{key}"
name = "{key}"
adapter = "fake"
kind = "desk"
domains = ["{key}.test"]

[access]
status = "open"
"""


STATEMENT_CONFIG = """\
[model]
provider = "fake"

[[statements]]
key = "pier_vote"
label = "Harbour Board statement on the pier vote"
date = 2025-03-02
patterns = ["pier vote"]
"""


@dataclass(frozen=True)
class StubCredit:
    citing: str
    to_source: str
    sentence_index: int
    evidence: str
    kind: str = "credit"
    target: str | None = None


class NewsCreditStub(FakeAdapter):
    """The fake adapter under domain ``news``, allowing tone, with credits by source name."""

    domain = "news"
    analyses = FAKE_ANALYSES | {"tone", "language", "statements"}

    def find_citations(self, doc, ctx):  # noqa: ANN001, ANN201
        out = []
        for index, sentence in enumerate(doc.sentences):
            for key, start, end in ctx.matcher.find(sentence):
                if key != doc.source:
                    out.append(StubCredit(doc.id, key, index, f"according to {sentence[start:end]}"))
        return out


@pytest.fixture
def stub(monkeypatch):
    from tracehound.adapters import base  # noqa: PLC0415

    base.reset_registry()
    point = importlib.metadata.EntryPoint(name="fake", value="tests.integration.test_pipeline_fake:NewsCreditStub",
                                          group=base.ENTRY_POINT_GROUP)
    loaded = base.load_registry([point])
    assert not loaded.rejected
    monkeypatch.setattr(base, "_current", loaded)
    yield loaded.adapters["fake"]
    base.reset_registry()


def filler(tag: str) -> str:
    return " ".join(f"{tag}{i} word{tag}{i}" for i in range(60))


RECORDS = [
    FakeRecord("alpha", "https://alpha.test/n/1", "Harbour Board approves the new pier", "2025-03-02",
               f"Rain fell. {filler('a')}.", summary="The Harbour Board approved a pier."),
    FakeRecord("beta", "https://beta.test/n/1", "Pier vote draws reaction", "2025-03-03",
               f"Harbour Board approves the new pier, according to alpha. {filler('b')}.",
               summary="Reaction to the Harbour Board pier vote."),
]


def test_model_pipeline_with_fake_provider(tmp_path, monkeypatch, capsys, stub):
    """Every stage exits OK; claims and CARRIES are written, every document gets a tone, beta's credit of alpha
    resolves to alpha's document, and the PageRank scores sum to 1."""
    sources = tmp_path / "sources"
    sources.mkdir()
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    (tmp_path / "base.toml").write_text(STATEMENT_CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    stub.load(RECORDS)
    runs = tmp_path / "runs"

    def cli(*argv: str) -> dict:
        code = main(["--json", "--runs-dir", str(runs), *argv])
        envelope = json.loads(capsys.readouterr().out)
        assert code == ExitCode.OK, (argv, envelope)
        return envelope["result"]

    cli("init", "demo", "--from-config", str(tmp_path / "base.toml"), "--adapter", "fake", "--topic", "t",
        "--subject", "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha,beta")
    cli("collect", "demo", "--offline")
    cli("cite", "demo")
    claims = cli("claims", "demo")
    assert claims["claims"] >= 1 and claims["requests"] >= 1
    resolved = cli("resolve", "demo")
    assert resolved["credits_resolved"] == 1
    cli("tone", "demo")
    cli("language", "demo")
    cli("rank", "demo")

    store = open_store(graph_path(runs / "demo"), read_only=True)
    try:
        nodes = store.read("graph_nodes")
        rels = store.read("graph_relationships")
        tone_rows = store.read("tone_rows")
        scores = [float(r["pagerank"]) for r in store.read("pagerank_scores", {"limit": 1_000_000})]
        coverage = {name: getattr(stats, name)(store) for name in ("first_reporter", "source_table", "timeline_daily")}
        later = stats.later_statements(store)
        later_by_source = stats.later_statements_by_source(store)
    finally:
        store.close()
    carries = [r for r in rels if r["type"] == "CARRIES"]
    assert carries and all(r["properties"].get("how") in {"asserted", "hedged", "denied", "label"} for r in carries)
    assert any(n["label"] == "Statement" for n in nodes)
    assert any(r["type"] == "MENTIONS" for r in rels)
    for name, bases in (("first_reporter", ("carriers",)), ("source_table", ("documents", "rated", "carrying_edges")),
                        ("timeline_daily", ("documents",))):
        assert coverage[name], name
        assert all(isinstance(row[b], int) for row in coverage[name] for b in bases), name
    assert later and all(isinstance(r["base"], int) for r in later)
    assert any(r["mentioning"] >= 1 for r in later)
    assert later_by_source and all(r["base"] >= 1 for r in later_by_source)
    docs = {dict(n["properties"])["canonical_url"]: dict(n["properties"])["id"]
            for n in nodes if n["label"] == "Document"}
    assert any(n["label"] == "Claim" for n in nodes)
    assert any(r["type"] == "CARRIES" for r in rels)
    assert len(tone_rows) == 2 and all(r["raters"] == 3 for r in tone_rows)
    credit = [(r["from_key"], r["to_key"]) for r in rels
              if r["type"] == "CITES" and r["properties"].get("resolution") == "claim_date"]
    assert credit == [(docs["https://beta.test/n/1"], docs["https://alpha.test/n/1"])]
    assert scores and math.isclose(sum(scores), 1.0, abs_tol=1e-9)
