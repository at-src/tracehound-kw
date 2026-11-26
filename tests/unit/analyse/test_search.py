"""Tests for ``tracehound search`` over Relate's full-text and vector indexes (Requirements 1.1, 49.7-49.11)."""

from __future__ import annotations

import hashlib
import json

import pytest

from tracehound.analyse.embed import HashedEmbedder
from tracehound.analyse.search import full_text_terms, search
from tracehound.cli import main
from tracehound.collect.rows import document_row
from tracehound.errors import ExitCode, UsageError
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path

PROFILE_TOML = """\
key = "alpha"
name = "alpha"
adapter = "fake"
kind = "desk"
domains = ["alpha.test"]

[access]
status = "open"
"""

# d2 and d3 share their full text, so their document scores tie; d1:1 and d2:0 share a sentence text,
# and so do d3:0 and d3:1, so those sentence scores tie.
DOCS = {"d1": ("Harbour plan approved", "The board met."),
        "d2": ("Other news", "Nothing new."),
        "d3": ("More news", "Nothing new.")}
TEXTS = {"d1": "The board met on Monday.", "d2": "A zebra crossing was painted.",
         "d3": "A zebra crossing was painted."}
SENTENCES = [("d1", 0, "The harbour plan was approved by the board."),
             ("d1", 1, "A zebra crossing was painted."),
             ("d2", 0, "A zebra crossing was painted."),
             ("d3", 0, "Ferry times changed."),
             ("d3", 1, "Ferry times changed.")]


def build(store) -> None:
    """Write the fixture through the real upsert queries."""
    store.write("upsert_sources", [{"key": "src", "in_corpus": True, "name": "src", "region": None, "kind": None,
                                    "access_status": None, "access_note": None}])
    store.write("upsert_documents", [
        document_row(id=i, status="ok", counted=True, date=f"2025-03-0{n + 1}", headline=h, summary=s,
                     url=f"https://alpha.test/{i}", canonical_url=f"https://alpha.test/{i}", copies=0)
        for n, (i, (h, s)) in enumerate(sorted(DOCS.items()))])
    store.write("upsert_published", [{"source_key": "src", "document_id": i} for i in sorted(DOCS)])
    store.write("upsert_texts", [{"doc_id": i, "text": t} for i, t in sorted(TEXTS.items())])
    vectors = HashedEmbedder().embed([t for _, _, t in SENTENCES])
    store.write("upsert_sentences", [
        {"key": f"{d}:{n}", "doc_id": d, "index": n, "text": t, "published_at": None, "embedding": v}
        for (d, n, t), v in zip(SENTENCES, vectors, strict=True)])
    store.write("upsert_claims", [{"key": "c1", "label": "harbour plan", "groups": [], "generation": 1}])
    store.write("upsert_carries", [{"doc_id": "d1", "claim_key": "c1", "sentence_indexes": [0], "quotes": []}])


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "g.rl")
    s.ensure_schema()
    build(s)
    yield s
    s.close()


def test_documents_sentences_and_ties(store):
    """Documents come from headline, summary and full text; sentences are nearest first with their claim; ties
    order by id, then key; two calls give identical results (Requirements 49.7-49.10)."""
    docs = search(store, "zebra", kind="documents")
    assert [r["id"] for r in docs["documents"]] == ["d2", "d3"]      # found only in the full text, tied
    assert docs["documents"][0]["score"] == docs["documents"][1]["score"]
    assert docs["documents"][0]["source"] == "src" and docs["sentences"] == []
    assert set(docs["documents"][0]) == {"id", "headline", "url", "source", "date", "score"}

    near = search(store, "harbour plan approved", kind="sentences")
    assert near["documents"] == []
    first = near["sentences"][0]
    assert (first["id"], first["key"], first["claim"]) == ("d1", "d1:0", "c1")
    assert first["text"] == SENTENCES[0][2]

    tied = search(store, "zebra crossing painted", kind="sentences", limit=2)["sentences"]
    assert [(r["key"], r["claim"]) for r in tied] == [("d1:1", None), ("d2:0", None)]
    ferry = search(store, "ferry times changed", kind="sentences", limit=2)["sentences"]
    assert [r["key"] for r in ferry] == ["d3:0", "d3:1"]

    both = search(store, "harbour plan")
    assert list(both) == ["documents", "sentences"]
    assert both["documents"][0]["id"] == "d1" and both["sentences"][0]["key"] == "d1:0"
    assert search(store, "harbour plan") == both


@pytest.mark.parametrize("text", ['"harbour plan"', 'harbour" AND (plan', "+harbour -plan~ ^2 [x] {y} \\ / ! && ||",
                                  "AND", "OR NOT"])
def test_parser_characters_do_not_crash(store, text):
    """Quotes and operator characters in the text become plain terms instead of a parser error
    (Requirement 49.7)."""
    result = search(store, text, kind="documents")
    if "harbour" in text:
        assert result["documents"][0]["id"] == "d1"
    assert full_text_terms('"Harbour" AND (plan)') == "harbour and plan"


def test_empty_text_is_a_usage_error(store):
    """Empty or whitespace text raises a usage error naming the text (Requirement 49.11)."""
    for text in ("", "   "):
        with pytest.raises(UsageError, match="text"):
            search(store, text)


@pytest.fixture
def run(tmp_path, monkeypatch, capsys, fake_adapter):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "alpha.toml").write_text(PROFILE_TOML, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"
    code = main(["--json", "--runs-dir", str(runs), "init", "demo", "--adapter", "fake", "--topic", "t",
                 "--subject", "S", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha"])
    assert code == ExitCode.OK, capsys.readouterr().out
    capsys.readouterr()
    s = open_store(graph_path(runs / "demo"))
    try:
        build(s)
    finally:
        s.close()

    def cli(*argv, as_json=True):
        code = main([*(["--json"] if as_json else []), "--runs-dir", str(runs), *argv])
        out = capsys.readouterr().out
        return code, json.loads(out) if as_json else out

    return cli, runs / "demo"


def _folder_hashes(run_dir):
    return {p.relative_to(run_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(run_dir.rglob("*")) if p.is_file()}


def test_search_cli_json_plain_and_read_only(run):
    """--json prints the envelope with both lists, plain output has two sections, and the .rl SHA-256 and every
    run-folder file are unchanged after search (Requirements 1.1, 49.7-49.10; Property 56)."""
    cli, run_dir = run
    before = _folder_hashes(run_dir)
    assert graph_path(run_dir).name in before
    code, env = cli("search", "demo", "harbour plan", "--limit", "3")
    assert code == ExitCode.OK, env["errors"]
    assert env["command"] == "search" and env["run"] == "demo" and env["ok"] is True
    assert env["result"]["documents"][0]["id"] == "d1"
    assert env["result"]["sentences"][0]["claim"] == "c1"
    assert len(env["result"]["sentences"]) <= 3
    code, env = cli("search", "demo", "zebra", "--kind", "documents")
    assert env["result"]["sentences"] == [] and [r["id"] for r in env["result"]["documents"]] == ["d2", "d3"]
    code, out = cli("search", "demo", '"zebra', as_json=False)
    assert code == ExitCode.OK
    assert "documents: 2" in out and "sentences:" in out
    assert _folder_hashes(run_dir) == before


def test_search_cli_usage_and_locked(run):
    """Empty or missing text exits USAGE naming the text; a graph held by a writer exits LOCKED
    (Requirements 49.11, 1.1)."""
    cli, run_dir = run
    for argv in (("search", "demo", "  "), ("search", "demo")):
        code, env = cli(*argv)
        assert code == ExitCode.USAGE, env
        assert "text" in env["errors"][0]["message"]
    holder = open_store(graph_path(run_dir))
    try:
        code, env = cli("search", "demo", "harbour")
    finally:
        holder.close()
    assert code == ExitCode.LOCKED, env
