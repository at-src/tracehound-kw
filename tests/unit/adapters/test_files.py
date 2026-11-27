"""The files adapter: any data in the standard JSON Lines format (spec more-adapters, Requirement 5, Property 6)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from tracehound.cli import main
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path, read_manifest

PROFILE = Path(__file__).resolve().parents[3] / "sources" / "files.toml"
TEXT = " ".join(f"word{i}" for i in range(150))
DOCS = [
    {"url": "https://a.test/1", "title": "Harbour Board approves the pier", "date": "2025-03-02", "source": "alpha",
     "summary": "The Harbour Board approved a pier.", "text": f"The Harbour Board approved a pier. {TEXT}.",
     "claims": [{"key": "pier", "label": "The Harbour Board approved the pier"}], "tone": [0, 1, 0]},
    {"url": "https://b.test/1", "title": "Pier vote draws reaction", "date": "2025-03-03", "source": "beta",
     "summary": "Reaction to the pier vote.", "type": "opinion",
     "cites": [{"url": "https://a.test/1", "kind": "link"}, {"source": "gamma", "kind": "credit",
                                                             "evidence": "according to Gamma"}],
     "claims": [{"key": "pier", "label": "The Harbour Board approved the pier"}], "tone": [-1, -1, None]},
    {"id": "memo-7", "title": "Board memo", "date": "2025-03-01", "source": "alpha", "cites": [], "tone": None},
    {"url": "https://b.test/2", "title": "Follow-up", "date": "2025-03-04", "source": "beta",
     "cites": [{"id": "memo-7", "kind": "reference"}]},
    {"title": "no address", "date": "2025-03-01", "source": "beta"},
    {"url": "https://b.test/3", "title": "Outside", "date": "2024-01-01", "source": "beta"},
]
SOURCES = [{"key": "alpha", "name": "Alpha Daily", "region": "Testland", "kind": "newspaper"},
           {"key": "beta", "name": "Beta News"}, {"key": "gamma", "name": "Gamma Wire", "kind": "news service"}]


def _setup(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    lines = [json.dumps(d) for d in DOCS] + ["{not json"]
    (data / "documents.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (data / "sources.jsonl").write_text("\n".join(json.dumps(s) for s in SOURCES) + "\n", encoding="utf-8")
    (tmp_path / "sources").mkdir()
    shutil.copy(PROFILE, tmp_path / "sources" / "files.toml")
    (tmp_path / "base.toml").write_text(
        '[model]\nprovider = "fake"\n\n[adapter]\nfolder = ' + json.dumps(str(data))
        + '\nnouns = {document = ["story", "stories"], source = ["outlet", "outlets"]}\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "runs"


def _cli(capsys, runs, *argv):
    code = main(["--json", "--runs-dir", str(runs), *argv])
    envelope = json.loads(capsys.readouterr().out)
    assert code in (ExitCode.OK, ExitCode.PARTIAL), json.dumps(envelope)[:3000]
    return envelope["result"]


def test_files_run_end_to_end(tmp_path, monkeypatch, capsys):
    """Requirements 5.1-5.7: valid lines become documents with sources and citations; invalid lines are counted
    unreadable; claims and tone given with the data are imported; the report uses the given nouns."""
    runs = _setup(tmp_path, monkeypatch)
    _cli(capsys, runs, "init", "f", "--from-config", str(tmp_path / "base.toml"), "--adapter", "files", "--topic",
         "t", "--subject", "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "files")
    result = _cli(capsys, runs, "run", "f")
    statuses = {s["stage"]: s["status"] for s in result["stages"]}
    assert statuses["report"] == "ok", statuses
    store = open_store(graph_path(runs / "f"), read_only=True)
    try:
        nodes = [dict(n["properties"]) | {"label": n["label"]} for n in store.read("graph_nodes")]
        rels = [dict(r["properties"]) | {"type": r["type"], "to": r["to_key"]} for r in store.read("graph_relationships")]
        tone = {r["id"]: r for r in store.read("tone_rows")}
    finally:
        store.close()
    docs = {n["canonical_url"]: n for n in nodes if n["label"] == "Document" and n.get("status") == "ok"}
    assert set(docs) == {"https://a.test/1", "https://b.test/1", "files:memo-7", "https://b.test/2"}
    unreadable = [n for n in nodes if n["label"] == "Document" and n.get("status") == "unreadable"]
    assert len(unreadable) == 2                                    # the line without url or id, and the bad JSON
    cites = {(r["kind"], r["resolution"], r["to"]) for r in rels if r["type"] == "CITES"}
    assert ("link", "url", docs["https://a.test/1"]["id"]) in cites
    assert ("reference", "external_id", docs["files:memo-7"]["id"]) in cites
    assert ("credit", "name", "gamma") in cites
    assert sum(r["type"] == "CARRIES" for r in rels) == 2
    assert len(tone) == 2
    report = json.loads((runs / "f" / "report" / "report.json").read_text(encoding="utf-8"))
    assert report["run"]["nouns"]["document"] == ["story", "stories"]
    stages = read_manifest(runs / "f")["generations"]["1"]["stages"]
    assert stages["claims"]["status"] == "ok" and stages["tone"]["status"] == "ok"


def test_loading_the_same_folder_again_changes_nothing(tmp_path, monkeypatch, capsys):
    """Property 6: an update over the same folder adds no document and leaves the figures unchanged."""
    runs = _setup(tmp_path, monkeypatch)
    _cli(capsys, runs, "init", "f", "--from-config", str(tmp_path / "base.toml"), "--adapter", "files", "--topic",
         "t", "--subject", "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "files")
    _cli(capsys, runs, "run", "f")

    def figures():
        store = open_store(graph_path(runs / "f"), read_only=True)
        try:
            return [store.read(q, {"limit": 100}) for q in ("documents_list", "claim_reach")]
        finally:
            store.close()

    before = figures()
    assert _cli(capsys, runs, "update", "f")["new_documents"] == 0
    assert figures() == before