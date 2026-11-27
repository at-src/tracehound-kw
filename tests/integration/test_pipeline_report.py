"""The whole pipeline through `tracehound run`, from init to the report folder (task 6.22; Requirements 1.7,
27.1, 27.11, 28.1, 28.9, 28.10, 31.1-31.7).

(a) The news-domain fake adapter with the fake model provider: every stage exits
    OK or is skipped, the report folder holds the site, the data, the explorer
    files and a reader page for every document read, and a second `run`
    resumes with every stage finished, leaving report.json and the graph
    byte-identical.
(b) The news adapter against synthetic outlets on a local HTTP server, with the
    fake model provider.
(c) The agent provider: `run` stops with AWAITING_MODEL; a scripted agent
    answers every pending request with the fake provider's answer; `run` is
    repeated until it completes, and the report's figures equal those of (a).
    The report folder is then served on an ephemeral port.
"""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from tests.integration.test_news_pipeline import A_URL, B_URL, profile_toml
from tests.integration.test_news_pipeline import proxy  # noqa: F401 (fixture)
from tests.integration.test_pipeline_fake import PROFILE_TOML, RECORDS, STATEMENT_CONFIG
from tests.integration.test_pipeline_fake import stub  # noqa: F401 (fixture)
from tracehound.cli import main
from tracehound.errors import ExitCode
from tracehound.model.provider import INPUT_NAME, META_NAME, ModelRequest, neutral_answer
from tracehound.report import export
from tracehound.report.serve import make_server, server_url
from tracehound.runs import MODEL_DIR, PIPELINE, RESPONSE_NAME, graph_path, read_manifest, write_manifest

pytestmark = pytest.mark.integration

SITE_FILES = {"index.html", "summary.html", "styles.css", "site.js", "explore.js", "language.js", "search.js",
              "site-data.js", "data.js", "app.js", "graph.js", "documents.js", "style.css", "report.json",
              "graph.json", "explorer.html", "explorer.js", "worker.js", "explorer-queries.json"}
ENGINE = ("vendor/relate/relate.js", "vendor/relate/relate_bg.wasm", "vendor/relate/trap.js",
          "vendor/relate/LICENSE", "vendor/relate/THIRDPARTY-NOTICES.md")
MAX_ROUNDS = 6


def _cli(capsys, runs: Path, *argv: str) -> tuple[int, dict]:
    code = main(["--json", "--runs-dir", str(runs), *argv])
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["exit_code"] == code
    return code, envelope


def _fake_run_setup(tmp_path: Path, monkeypatch, stub, provider: str) -> Path:  # noqa: ANN001, F811
    sources = tmp_path / "sources"
    sources.mkdir()
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    (tmp_path / "base.toml").write_text(STATEMENT_CONFIG.replace('provider = "fake"', f'provider = "{provider}"'),
                                        encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    stub.load(RECORDS)
    return tmp_path / "runs"


def _init_fake(capsys, runs: Path, tmp_path: Path) -> None:
    code, envelope = _cli(capsys, runs, "init", "demo", "--from-config", str(tmp_path / "base.toml"), "--adapter",
                          "fake", "--topic", "t", "--subject", "Harbour Board", "--start", "2025-03-01", "--end",
                          "2025-03-31", "--sources", "alpha,beta")
    assert code == ExitCode.OK, envelope["errors"]


def _assert_completed(envelope: dict) -> None:
    result = envelope["result"]
    assert [s["stage"] for s in result["stages"]] == list(PIPELINE), result
    assert {s["status"] for s in result["stages"]} <= {"ok", "skipped"}, result
    assert result["stopped_at"] is None and result["not_run"] == []


def _assert_report_folder(run_dir: Path) -> dict:
    folder = run_dir / export.DEFAULT_OUT
    assert SITE_FILES <= {p.name for p in folder.iterdir()}
    assert all((folder / rel).is_file() for rel in ENGINE)
    report = export.read_report(folder / export.REPORT_FILE)
    assert report["run"]["graph_sha256"] == export.file_sha256(graph_path(run_dir))
    rows = report["sections"]["documents"]["rows"]
    read = [r for r in rows if r.get("text_status") in export.READABLE]
    assert read, "no document was read"
    for row in read:
        assert row["reader"] == f"articles/{row['id']}.html"
        assert (folder / row["reader"]).is_file()
    assert len(list((folder / export.ARTICLES_DIR).glob("*.html"))) == len(read)
    return report


def _figures(report: dict) -> dict:
    """What the reports of two runs over the same documents must agree on: the sections, the findings and the
    limits other than model usage (which names the provider)."""
    limits = {k: v for k, v in report["limits"].items() if k != "model_usage"}
    return {"sections": report["sections"], "findings": report["findings"], "limits": limits,
            "section_order": report["section_order"], "analyses_ran": sorted(report["run"]["analyses_ran"])}


def test_run_with_fake_provider_builds_the_report(tmp_path, monkeypatch, capsys, stub):  # noqa: F811
    """(a) Every stage exits OK or is skipped; the report folder is complete; a second run resumes and leaves
    report.json byte-identical."""
    runs = _fake_run_setup(tmp_path, monkeypatch, stub, "fake")
    _init_fake(capsys, runs, tmp_path)
    code, envelope = _cli(capsys, runs, "run", "demo", "--offline")
    assert code == ExitCode.OK, envelope["errors"]
    _assert_completed(envelope)
    statuses = {s["stage"]: s["status"] for s in envelope["result"]["stages"]}
    assert statuses["tone"] == statuses["claims"] == "ok"
    run_dir = runs / "demo"
    report = _assert_report_folder(run_dir)
    assert report["findings"]
    first = (run_dir / "report" / "report.json").read_bytes()
    graph_before = graph_path(run_dir).read_bytes()

    # A second run resumes: every stage is already finished, nothing is run again, and the report is unchanged.
    code, envelope = _cli(capsys, runs, "run", "demo", "--offline")
    assert code == ExitCode.OK, envelope["errors"]
    _assert_completed(envelope)
    assert all(s.get("already_finished") for s in envelope["result"]["stages"])
    assert (run_dir / "report" / "report.json").read_bytes() == first
    assert graph_path(run_dir).read_bytes() == graph_before

    # A tone recorded as partial is run again, with every stage after it; the report's figures are unchanged.
    manifest = read_manifest(run_dir)
    manifest["generations"]["1"]["stages"]["tone"]["status"] = "partial"
    write_manifest(run_dir, manifest)
    code, envelope = _cli(capsys, runs, "run", "demo", "--offline")
    assert code == ExitCode.OK, envelope["errors"]
    _assert_completed(envelope)
    later = PIPELINE[PIPELINE.index("tone"):]
    assert {s["stage"]: bool(s.get("already_finished")) for s in envelope["result"]["stages"]} == \
        {stage: stage not in later for stage in PIPELINE}
    assert _figures(export.read_report(run_dir / "report" / "report.json")) == _figures(report)


def test_run_news_adapter_over_local_http(tmp_path, monkeypatch, capsys, proxy):  # noqa: F811
    """(b) The news adapter against synthetic outlets on 127.0.0.1 with the fake model provider: every stage
    exits OK or is skipped and the report folder is complete."""
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "gazette.toml").write_text(profile_toml("gazette", "Harbour Gazette",
                                                       ["harbourgazette.test", "gazette-news.test"]),
                                          encoding="utf-8")
    (sources / "courier.toml").write_text(profile_toml("courier", "Bay Courier", ["baycourier.test"]),
                                          encoding="utf-8")
    (tmp_path / "base.toml").write_text('[model]\nprovider = "fake"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"
    code, envelope = _cli(capsys, runs, "init", "p", "--from-config", str(tmp_path / "base.toml"), "--adapter",
                          "news", "--topic", "t", "--subject", "Harbour Board", "--start", "2025-03-01", "--end",
                          "2025-03-07", "--sources", "gazette,courier")
    assert code == ExitCode.OK, envelope["errors"]
    code, envelope = _cli(capsys, runs, "run", "p")
    assert code == ExitCode.OK, envelope["errors"]
    _assert_completed(envelope)
    report = _assert_report_folder(runs / "p")
    urls = {r.get("url") for r in report["sections"]["documents"]["rows"]}
    assert {A_URL, B_URL} <= urls
    names = {r.get("source_name") for r in report["sections"]["documents"]["rows"]}
    assert {"Harbour Gazette", "Bay Courier"} <= names


def _answer_pending(run_dir: Path) -> int:
    """The scripted agent: answer every pending request with the fake provider's default answer."""
    answered = 0
    for meta_path in sorted((run_dir / MODEL_DIR).glob(f"*/*/{META_NAME}")):
        folder = meta_path.parent
        if (folder / RESPONSE_NAME).exists():
            continue
        if json.loads(meta_path.read_text(encoding="utf-8")).get("status") != "pending":
            continue
        request = ModelRequest(**json.loads((folder / INPUT_NAME).read_text(encoding="utf-8")))
        (folder / RESPONSE_NAME).write_text(neutral_answer(request), encoding="utf-8")
        answered += 1
    return answered


def _get(url: str) -> tuple[int, str, bytes]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=10) as reply:
        return reply.status, reply.headers.get("Content-Type", ""), reply.read()


def test_run_with_agent_provider_then_serve(tmp_path, monkeypatch, capsys, stub):  # noqa: F811
    """(c) `run` stops with AWAITING_MODEL until the agent has answered; then it completes, and the report's
    figures equal those of a fake-provider run over the same documents. The report folder is then served on an
    ephemeral port: index.html, explorer.html and relate_bg.wasm (application/wasm)."""
    base = tmp_path / "fake"
    base.mkdir()
    runs_fake = _fake_run_setup(base, monkeypatch, stub, "fake")
    _init_fake(capsys, runs_fake, base)
    code, envelope = _cli(capsys, runs_fake, "run", "demo", "--offline")
    assert code == ExitCode.OK, envelope["errors"]
    expected = _figures(export.read_report(runs_fake / "demo" / "report" / "report.json"))

    agent = tmp_path / "agent"
    agent.mkdir()
    runs = _fake_run_setup(agent, monkeypatch, stub, "agent")
    _init_fake(capsys, runs, agent)
    run_dir = runs / "demo"
    code, envelope = _cli(capsys, runs, "run", "demo", "--offline")
    assert code == ExitCode.AWAITING_MODEL, envelope["errors"]
    first_stop = envelope["result"]["stopped_at"]
    assert first_stop in ("claims", "tone")
    assert envelope["result"]["stages"][-1]["status"] == "awaiting_model"
    assert not (run_dir / "report" / "index.html").exists()
    rounds = 0
    while code == ExitCode.AWAITING_MODEL:
        rounds += 1
        assert rounds <= MAX_ROUNDS, envelope["result"]
        assert _answer_pending(run_dir) >= 1
        code, envelope = _cli(capsys, runs, "run", "demo", "--offline")
    assert code == ExitCode.OK, envelope["errors"]
    _assert_completed(envelope)
    report = _assert_report_folder(run_dir)
    assert _figures(report) == expected
    assert report["limits"]["model_usage"]["provider"] == "agent"

    server = make_server(run_dir / "report", port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    thread.start()
    try:
        url = server_url(server)
        status, ctype, body = _get(url + "index.html")
        assert status == 200 and ctype.startswith("text/html") and b'href="explorer.html"' in body
        status, ctype, body = _get(url + "explorer.html")
        assert status == 200 and ctype.startswith("text/html") and b"explorer.js" in body
        status, ctype, body = _get(url + "vendor/relate/relate_bg.wasm")
        assert status == 200 and ctype == "application/wasm"
        assert body == (run_dir / "report" / "vendor" / "relate" / "relate_bg.wasm").read_bytes()
        status, ctype, body = _get(url + "explorer-queries.json")
        assert status == 200 and json.loads(body)["saved"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
