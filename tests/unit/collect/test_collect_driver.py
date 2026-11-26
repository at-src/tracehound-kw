"""The collection driver and the collect subcommand (Requirements 4.5, 4.6, 8.1-8.10, 10.4, 12.1-12.8, 13.1)."""

from __future__ import annotations

import datetime
import json

import pytest

from tracehound.cli import main
from tracehound.collect.fetch import Fetcher
from tracehound.collect.records import doc_id
from tracehound.collect.run import collect
from tracehound.config import (
    CollectSettings,
    PrimarySettings,
    RunConfig,
    SourcesSettings,
    Subject,
    Window,
    load_run_config,
)
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.profiles import AccessNotes, SourceProfile
from tracehound.runs import graph_path, read_manifest
from tests.fakes.adapter import FakeAdapter, FakeRecord
from tests.fakes.transport import FakeClock, FakeTransport, response

BODY = " ".join(f"word{i} harbour{i} vote{i}" for i in range(40))
RELEVANT = f"The Harbour Board met. {BODY}"


def url(source: str, n: object) -> str:
    return f"https://{source}.test/n/{n}"


RECORDS = [
    FakeRecord("alpha", url("alpha", 1), "Harbour Board vote", "2025-03-02", RELEVANT,
               summary=" ".join(f"s{i}" for i in range(40))),
    FakeRecord("alpha", url("alpha", 2), "Harbour Board paywalled", "2025-03-03", RELEVANT, unreadable="paywall"),
    FakeRecord("alpha", url("alpha", 3), "Weather", "2025-03-04", "Rain and wind all week."),
    FakeRecord("alpha", url("alpha", 4), "Harbour Board later", "2025-04-02", RELEVANT),
    FakeRecord("alpha", url("alpha", 5), "Harbour Board empty", "2025-03-05", ""),
    FakeRecord("beta", url("beta", 1), "Harbour Board vote (copy)", "2025-03-06", RELEVANT),
    FakeRecord("beta", url("beta", 2), "Harbour Board undated", None, "The Harbour Board spoke today."),
]
PRIMARY_URL = "https://gov.test/filing"


def profile(key: str) -> SourceProfile:
    return SourceProfile(key=key, name=key.title(), adapter="fake", kind="desk", region="north",
                         domains=(f"{key}.test",), aliases=(), access=AccessNotes("open"))


PROFILES = {"alpha": profile("alpha"), "beta": profile("beta")}


def make_config(tmp_path, **over) -> RunConfig:
    values = dict(name="demo", adapter="fake", topic="t", subject=Subject("Harbour Board"),
                  window=Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 31)),
                  sources=SourcesSettings(("alpha", "beta"), tmp_path),
                  primary=PrimarySettings(urls=(PRIMARY_URL,)))
    values.update(over)
    return RunConfig(**values)


def make_run(tmp_path):
    """A run folder with a graph holding the generation 1 Run node."""
    run_dir = tmp_path / "demo"
    run_dir.mkdir(parents=True, exist_ok=True)
    store = open_store(graph_path(run_dir))
    store.ensure_schema()
    store.run("upsert_run", {"id": "demo-g0001", "props": {"name": "demo", "generation": 1}})
    store.close()
    return run_dir


def run_collect(tmp_path, run_dir, records=RECORDS, wrap=None, **kwargs):
    clock = FakeClock()
    transport = FakeTransport(clock, {PRIMARY_URL: [response(200, b"<title>Filing</title>")]})
    fetcher = Fetcher(CollectSettings(), run_dir / "cache", 1, clock=clock,
                      transport=transport)
    config = kwargs.pop("config", None) or make_config(tmp_path)
    store = open_store(graph_path(run_dir))
    try:
        target = wrap(store) if wrap is not None else store
        change = collect(config, FakeAdapter(records), target, run_dir, fetcher, profiles=PROFILES, **kwargs)
        nodes = store.read("graph_nodes")
        rels = store.read("graph_relationships")
    finally:
        store.close()
    return change, nodes, rels


class WriteSpy:
    """A store that records the rows sent to each write query and passes every call on."""

    def __init__(self, store):
        self.store = store
        self.writes: dict[str, list] = {}

    def write(self, query, rows, **kwargs):
        rows = list(rows)
        self.writes.setdefault(query, []).extend(rows)
        return self.store.write(query, rows, **kwargs)

    def __getattr__(self, name):
        return getattr(self.store, name)


def props(nodes, label):
    return {n["key"]: dict(n["properties"]) for n in nodes if n["label"] == label}


def collect_files(run_dir):
    return {p.name: p.read_bytes() for p in sorted((run_dir / "collect").iterdir())}


def stored_texts(run_dir):
    """Every document's Text as {document id: text}, read through text_of, with the number of Text nodes."""
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        ids = sorted(n["key"] for n in store.read("graph_nodes") if n["label"] == "Document")
        linked = {r["id"]: r["text"] for i in ids for r in store.read("text_of", {"id": i})}
        total = sum(r["count"] for r in store.read("node_counts") if r["label"] == "Text")
    finally:
        store.close()
    return linked, total


def test_collect_writes_documents_sources_counts_and_files(tmp_path):
    """Kept, unreadable and primary documents are written with their counted flag, ids and copies; documents
    that are not relevant are not written; the funnel counts hold; a rerun changes nothing
    (Requirements 8.1-8.10, 10.4, 12.1-12.8, 13.1)."""
    run_dir = make_run(tmp_path)
    change, nodes, rels = run_collect(tmp_path, run_dir)
    docs = props(nodes, "Document")

    kept, copy_url = doc_id(url("alpha", 1)), url("beta", 1)
    assert docs[kept]["status"] == "ok" and docs[kept]["counted"] is True
    assert docs[kept]["copies"] == 1 and docs[kept]["copy_urls"] == [copy_url]
    assert docs[kept]["summary"] == " ".join(f"s{i}" for i in range(40)) and "text" not in docs[kept]
    assert doc_id(copy_url) not in docs and doc_id(url("alpha", 3)) not in docs
    paywalled = docs[doc_id(url("alpha", 2))]
    assert (paywalled["status"], paywalled["reason"], paywalled["counted"]) == ("unreadable", "paywall", False)
    assert docs[doc_id(url("alpha", 5))]["reason"] == "empty_text"
    primary = docs[doc_id(PRIMARY_URL)]
    assert (primary["type"], primary["counted"], primary["headline"]) == ("primary", False, "Filing")
    assert set(change.new_ids) == {kept, doc_id(url("beta", 2))} and not change.partial

    alpha, beta = change.completeness["alpha"], change.completeness["beta"]
    assert (alpha.listed, alpha.skipped_window, alpha.attempted, alpha.not_relevant, alpha.read_full) == (5, 1, 4, 1, 1)
    assert alpha.unreadable == {"empty_text": 1, "paywall": 1}
    assert (beta.copies, beta.read_full, beta.undated) == (1, 1, 1)
    sources = props(nodes, "Source")
    assert sources["alpha"]["listed"] == 5 and json.loads(sources["alpha"]["unreadable_reasons"])["paywall"] == 1
    assert sources["site_gov_test"]["in_corpus"] is False
    published = {(r["from_key"], r["to_key"]) for r in rels if r["type"] == "PUBLISHED"}
    assert ("alpha", kept) in published and ("alpha", doc_id(url("alpha", 2))) in published

    outcomes = {json.loads(line)["canonical_url"]: json.loads(line)["outcome"]
                for line in (run_dir / "collect" / "candidates.jsonl").read_text(encoding="utf-8").splitlines()}
    assert outcomes[url("alpha", 2)] == "unreadable:paywall" and outcomes[copy_url] == "copy"
    assert outcomes[url("alpha", 3)] == "not_relevant" and outcomes[url("alpha", 1)] == "kept"

    files = collect_files(run_dir)
    texts, total = stored_texts(run_dir)
    extracted = {r["id"]: r["text"] for r in map(json.loads, (run_dir / "collect" / "extracted.jsonl")
                                                 .read_text(encoding="utf-8").splitlines())
                 if r["outcome"] == "kept"}
    read = {k for k, d in docs.items() if d["status"] == "ok" and d.get("text_status") in ("full", "partial")}
    assert set(texts) == read == set(extracted) and total == len(read)
    assert all(texts[k] == extracted[k] for k in texts)
    spy = {}
    again, nodes2, rels2 = run_collect(tmp_path, run_dir, wrap=lambda s: spy.setdefault("store", WriteSpy(s)))
    assert spy["store"].writes.get("upsert_texts", []) == []     # nothing new: no Text rows sent
    assert (nodes2, rels2) == (nodes, rels)
    assert stored_texts(run_dir) == (texts, total)
    assert collect_files(run_dir) == files
    assert again.completeness == change.completeness


def test_cap_makes_the_run_partial(tmp_path):
    """A source that reaches its page cap counts the rest as skipped_cap and the run is partial (Requirement 8.6)."""
    change, _, _ = run_collect(tmp_path, make_run(tmp_path), max_pages=1)
    assert change.partial and change.completeness["alpha"].skipped_cap == 3


PROFILE_TOML = """\
key = "{key}"
name = "{key}"
adapter = "fake"
kind = "desk"
domains = ["{key}.test"]

[access]
status = "open"
"""


def test_collect_subcommand_end_to_end(tmp_path, monkeypatch, capsys, fake_adapter):
    """`tracehound --json collect` on an initialised fake run exits OK with per-source counts and totals;
    --archive-fallback is recorded in run.toml and the manifest (Requirements 8.1, 8.10, 12.1)."""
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
    code, envelope = cli("collect", "demo", "--offline", "--archive-fallback")
    assert code == ExitCode.OK, envelope["errors"]
    result = envelope["result"]
    assert result["sources"]["alpha"]["listed"] == 5 and result["totals"]["read_full"] == 2
    assert result["totals"]["unreadable"] == {"empty_text": 1, "paywall": 1}
    run_dir = runs / "demo"
    assert load_run_config(run_dir / "run.toml").collect.archive_fallback is True
    manifest = read_manifest(run_dir)
    assert manifest["generations"]["1"]["fetch_policy"] == {"archive_fallback": True}
    assert manifest["generations"]["1"]["stages"]["collect"]["status"] == "ok"

    code, envelope = cli("collect", "demo", "--source", "gamma")
    assert code == ExitCode.USAGE


@pytest.mark.parametrize("max_pages, expected", [(None, ExitCode.OK), (1, ExitCode.PARTIAL)])
def test_collect_subcommand_exit_codes(tmp_path, monkeypatch, capsys, fake_adapter, max_pages, expected):
    """collect exits PARTIAL when a page cap is reached, OK otherwise (Requirement 8.6)."""
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "alpha.toml").write_text(PROFILE_TOML.format(key="alpha"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    fake_adapter.load(RECORDS)
    runs = str(tmp_path / "runs")
    main(["--json", "--runs-dir", runs, "init", "demo", "--adapter", "fake", "--topic", "t", "--subject",
          "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha"])
    capsys.readouterr()
    extra = [] if max_pages is None else ["--max-pages", str(max_pages)]
    assert main(["--json", "--runs-dir", runs, "collect", "demo", "--offline", *extra]) == expected
