"""The finished examples (Requirements 38.1-38.5, 37.1)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
RUNS = sorted(p for p in EXAMPLES.iterdir() if p.is_dir()) if EXAMPLES.is_dir() else []
ALLOWED_TOP = {"run.toml", "manifest.json", "report"}


def test_a_news_and_a_papers_example_exist():
    """Requirement 38.1: news coverage (by any adapter, reported in stories and outlets) and a papers run."""
    adapters = {json.loads((r / "manifest.json").read_text(encoding="utf-8")).get("adapter") for r in RUNS}
    nouns = [json.loads((r / "report" / "report.json").read_text(encoding="utf-8"))["run"]["nouns"] for r in RUNS]
    assert "papers" in adapters
    assert any(n["document"][0] == "story" and n["source"][0] == "outlet" for n in nouns)


@pytest.mark.parametrize("run", RUNS, ids=[r.name for r in RUNS])
def test_example_is_finished_and_holds_only_allowed_files(run):
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    stages = manifest["generations"][str(max(int(g) for g in manifest["generations"]))]["stages"]
    assert stages["report"]["status"] == "ok"
    assert all(s["status"] in ("ok", "partial", "skipped") for s in stages.values())
    assert {p.name for p in run.iterdir()} == ALLOWED_TOP | {f"{run.name}.rl"}
    assert not (run / "report" / "articles").exists() and not (run / "model").exists()
    report = json.loads((run / "report" / "report.json").read_text(encoding="utf-8"))
    assert report["run"]["graph_sha256"] == hashlib.sha256((run / f"{run.name}.rl").read_bytes()).hexdigest()
    graph = (run / "report" / "graph.json").read_text(encoding="utf-8")
    assert '"Text"' not in graph and '"Sentence"' not in graph
    assert not list(run.rglob("*.auth-token")) and not list(run.rglob(".env*"))