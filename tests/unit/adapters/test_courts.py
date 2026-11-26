"""The courts adapter on synthetic CourtListener search responses (outline spec more-adapters, Requirement 1)."""

from __future__ import annotations

import json
import shutil
import urllib.parse
from pathlib import Path

from tracehound.adapters.courts import CourtsAdapter
from tracehound.cli import main
from tracehound.collect import fetch
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path

PROFILE = Path(__file__).resolve().parents[3] / "sources" / "courtlistener.toml"


def ruling(cluster: int, day: str, cites: list[int], name: str, court: str = "scotus") -> dict:
    return {"cluster_id": cluster, "caseName": name, "dateFiled": day, "court_id": court,
            "court": "Supreme Court of the United States", "citation": [f"{cluster} U.S. 1"], "citeCount": cluster,
            "syllabus": f"{name} concerns agency deference.", "judge": "Roberts",
            "opinions": [{"id": cluster * 10, "cites": [c * 10 for c in cites], "snippet": "Courts decide <mark>law</mark>."}]}


# 3 is the seed; it cites 1 and 2; 4 cites 3.
RULINGS = {1: ruling(1, "1984-06-25", [], "Chevron v. NRDC"), 2: ruling(2, "1803-02-24", [], "Marbury v. Madison"),
           3: ruling(3, "2024-06-28", [1, 2], "Loper Bright v. Raimondo"), 4: ruling(4, "2025-01-10", [3], "Later v. Case")}


class FakeCourtListener:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    def get(self, url, *, headers, max_bytes, max_redirects, timeout):  # noqa: ANN001, ANN201, ARG002
        self.calls.append((url, headers.get("Authorization")))
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)).get("q", "")
        if query.startswith("cluster_id:"):
            rows = [RULINGS[int(query.split(":")[1])]]
        elif query.startswith("id:("):
            ids = {int(i) // 10 for i in query[4:-1].split(" OR ")}
            rows = [RULINGS[i] for i in sorted(ids)]
        elif query.startswith("cites:("):
            rows = [RULINGS[4]] if "30" in query else []
        else:
            rows = []
        body = {"count": len(rows), "next": None, "results": rows}
        return fetch.TransportResponse(200, {"content-type": "application/json"}, json.dumps(body).encode(), url,
                                       False, 0)


def _setup(tmp_path, monkeypatch):
    fake = FakeCourtListener()
    monkeypatch.setattr(fetch, "UrllibTransport", lambda: fake)
    monkeypatch.setattr(fetch.SystemClock, "sleep", lambda self, s: None)
    (tmp_path / "sources").mkdir()
    shutil.copy(PROFILE, tmp_path / "sources" / "courtlistener.toml")
    (tmp_path / "base.toml").write_text('[model]\nprovider = "fake"\n\n[adapter]\nseeds = ["cluster:3"]\n',
                                        encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return fake


def _cli(capsys, runs, *argv):
    code = main(["--json", "--runs-dir", str(runs), *argv])
    return code, json.loads(capsys.readouterr().out)


INIT = ("init", "c", "--adapter", "courts", "--topic", "t", "--subject", "Chevron", "--start", "1800-01-01",
        "--end", "2026-12-31", "--sources", "courtlistener")


def test_settings_checks():
    adapter = CourtsAdapter()
    assert adapter.check_settings({"seeds": ["cluster:9986254"], "courts": ["scotus"]}) == []
    assert len(adapter.check_settings({"seeds": ["9986254"], "token_env": "lower", "courts": ["SCOTUS!"]})) == 3


def test_missing_token_is_usage_before_any_request(tmp_path, monkeypatch, capsys):
    """Requirement 1.3: no token exits USAGE naming the variable, and nothing is requested."""
    fake = _setup(tmp_path, monkeypatch)
    monkeypatch.delenv("COURTLISTENER_API_TOKEN", raising=False)
    runs = tmp_path / "runs"
    assert _cli(capsys, runs, *INIT, "--from-config", str(tmp_path / "base.toml"))[0] == ExitCode.OK
    code, envelope = _cli(capsys, runs, "collect", "c")
    assert code == ExitCode.USAGE and "COURTLISTENER_API_TOKEN" in json.dumps(envelope)
    assert fake.calls == []


def test_courts_run_end_to_end(tmp_path, monkeypatch, capsys):
    """Requirements 1.1, 1.2: the seed, the rulings it cites and a ruling citing it, linked by reference
    citations; the token goes only to the API host."""
    fake = _setup(tmp_path, monkeypatch)
    monkeypatch.setenv("COURTLISTENER_API_TOKEN", "test-token-not-real")
    runs = tmp_path / "runs"
    assert _cli(capsys, runs, *INIT, "--from-config", str(tmp_path / "base.toml"))[0] == ExitCode.OK
    code, envelope = _cli(capsys, runs, "run", "c")
    assert code == ExitCode.OK, envelope
    assert all(auth == "Token test-token-not-real" for url, auth in fake.calls)
    assert all(urllib.parse.urlsplit(url).hostname == "www.courtlistener.com" for url, _ in fake.calls)
    store = open_store(graph_path(runs / "c"), read_only=True)
    try:
        rels = [dict(r["properties"]) | {"type": r["type"]} for r in store.read("graph_relationships")]
        nodes = [dict(n["properties"]) | {"label": n["label"]} for n in store.read("graph_nodes")]
    finally:
        store.close()
    assert {n["headline"] for n in nodes if n["label"] == "Document"} == {r["caseName"] for r in RULINGS.values()}
    cites = [r for r in rels if r["type"] == "CITES"]
    assert len(cites) == 3 and {r["kind"] for r in cites} == {"reference"}
    assert any(n["label"] == "Source" and n["key"] == "court_scotus" for n in nodes)
    assert "test-token-not-real" not in "".join(p.read_text(errors="ignore") for p in (runs / "c").rglob("*")
                                                 if p.is_file() and p.suffix in (".json", ".jsonl", ".toml"))