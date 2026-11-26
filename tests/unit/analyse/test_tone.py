"""Tone stage and the tone subcommand (Requirements 20.2, 20.3, 21.6-21.8, 22.1-22.11)."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.analyse import tone
from tracehound.analyse.tone import (
    MISSING_SCORE,
    ToneItem,
    ValidationError,
    aggregate,
    agreement,
    rater_order,
    tone_batches,
    validate_tone_response,
)
from tracehound.cli import main
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.model.delimit import DATA_CLOSE, DATA_OPEN
from tracehound.model.provider import FakeProvider, ModelRequest, quoted_items
from tracehound.runs import graph_path, read_manifest
from tests.fakes.adapter import FAKE_ANALYSES, FakeAdapter, FakeRecord
from tests.unit.analyse.test_citations import PROFILE_TOML

SUBJECT = "Harbour Board"
LONG_SUMMARY = "The Harbour Board summary. " + " ".join(f"w{i}" for i in range(300))


class NewsStubAdapter(FakeAdapter):
    """The fake adapter under domain ``news``, allowing tone, so the tone stage runs for it."""

    domain = "news"
    analyses = FAKE_ANALYSES | {"tone"}


@pytest.fixture
def news_stub(monkeypatch):
    from tracehound.adapters import base  # noqa: PLC0415

    base.reset_registry()
    point = importlib.metadata.EntryPoint(name="fake", value="tests.unit.analyse.test_tone:NewsStubAdapter",
                                          group=base.ENTRY_POINT_GROUP)
    loaded = base.load_registry([point])
    assert not loaded.rejected
    monkeypatch.setattr(base, "_current", loaded)
    yield loaded.adapters["fake"]
    base.reset_registry()


def _records():
    def text(tag):
        return "The Harbour Board met. " + " ".join(f"{tag}{i} word{tag}{i}" for i in range(60))

    return [FakeRecord(key, f"https://{key}.test/n/{i}", f"Harbour Board story {key} {i}", f"2025-03-0{i}",
                       text(f"{key}{i}x"), summary=f"{LONG_SUMMARY} {key}{i}")
            for key in ("alpha", "beta") for i in range(1, 4)]


def _make_run(root, monkeypatch, capsys, adapter):
    """A collected news-domain run ``demo`` with six counted documents and tone_batch_size 4."""
    sources = root / "sources"
    sources.mkdir(parents=True)
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    (root / "base.toml").write_text("[model]\ntone_batch_size = 4\n", encoding="utf-8")
    monkeypatch.chdir(root)
    adapter.load(_records())
    runs = root / "runs"

    def cli(*argv):
        code = main(["--json", "--runs-dir", str(runs), *argv])
        return code, json.loads(capsys.readouterr().out)

    code, env = cli("init", "demo", "--from-config", str(root / "base.toml"), "--adapter", "fake", "--topic", "t",
                    "--subject", SUBJECT, "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha,beta")
    assert code == ExitCode.OK, env["errors"]
    code, env = cli("collect", "demo", "--offline")
    assert code == ExitCode.OK, env["errors"]
    return runs / "demo", cli


def _rater(request: ModelRequest) -> int:
    return int(request.request_id.split("-r", 1)[1].split("-", 1)[0])


def _base(request_id: str) -> str:
    """The request id without its content hash."""
    return request_id.rsplit("-h", 1)[0]


def scripted(request: ModelRequest) -> str:
    """A scripted rater: a score from the id and the rater, so raters disagree on some documents."""
    scores = [{"id": item["id"],
               "score": int(hashlib.sha256(f"{item['id']}{_rater(request)}".encode()).hexdigest(), 16) % 3 - 1}
              for item in quoted_items(request.user)]
    return json.dumps({"scores": scores})


def _use(monkeypatch, provider):
    monkeypatch.setattr(tone, "make_provider", lambda settings, run_dir: provider)
    return provider


def _graph(run_dir):
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        return store.read("tone_rows"), store.read("run_info")[0]
    finally:
        store.close()


def _tone_run_props(run):
    return {k: run[k] for k in ("tone_exact_agreement", "tone_within_one_agreement", "tone_rated_by_three",
                                "tone_failed_batches")}


# ---------------------------------------------------------------------------
# Requests, batches and orders
# ---------------------------------------------------------------------------


def test_requests_carry_only_items_three_raters_and_rerun_is_stable(tmp_path, monkeypatch, capsys, news_stub):
    """Six documents in batches of 4 and 2 give three separate requests per batch, each quoting only id,
    headline and full summary, never a score, in a different order per rater; a rerun with the same answers
    writes the same values (Requirements 20.2, 21.6, 22.1-22.4, 22.6-22.9)."""
    run_dir, cli = _make_run(tmp_path, monkeypatch, capsys, news_stub)
    fake = _use(monkeypatch, FakeProvider(scripted))
    code, env = cli("tone", "demo")
    assert code == ExitCode.OK, env["errors"]
    assert [_base(r.request_id) for r in fake.calls] == [f"tone-g0001-{b:04d}-r{r}" for b in (1, 2)
                                                          for r in (1, 2, 3)]
    for request in fake.calls:
        assert request.attempt == 1 and request.user.count(DATA_OPEN) == 1 and request.user.count(DATA_CLOSE) == 1
        items = quoted_items(request.user)
        assert all(set(item) == {"id", "headline", "summary"} for item in items)
        assert all(item["summary"].startswith(LONG_SUMMARY) for item in items)   # the full, unclipped summary
        assert '"score"' not in request.user and SUBJECT in request.user
    orders = [[i["id"] for i in quoted_items(r.user)] for r in fake.calls[:3]]
    first_batch = sorted(orders[0])
    assert all(sorted(o) == first_batch for o in orders) and len(first_batch) == 4
    assert len({tuple(o) for o in orders}) > 1
    assert [len(quoted_items(r.user)) for r in fake.calls[3:]] == [2, 2, 2]

    rows, run = _graph(run_dir)
    assert len(rows) == 6 and all(r["raters"] == 3 and len(r["tone_scores"]) == 3 for r in rows)
    assert run["tone_rated_by_three"] == 6 and run["tone_failed_batches"] == 0
    assert run["model_requests"] == 6
    assert read_manifest(run_dir)["usage"]["generations"]["1"]["stages"]["tone"]["requests"] == 6
    assert env["result"]["rated"] == 6

    code, _ = cli("tone", "demo")
    assert code == ExitCode.OK
    rows2, run2 = _graph(run_dir)
    assert rows2 == rows and _tone_run_props(run2) == _tone_run_props(run)


def test_manifest_usage_matches_run_node_after_tone(tmp_path, monkeypatch, capsys, news_stub):
    """After tone, manifest.json keeps the stage's model usage, equal to the Run node's (Requirements 20.8,
    20.9)."""
    run_dir, cli = _make_run(tmp_path, monkeypatch, capsys, news_stub)
    _use(monkeypatch, FakeProvider(scripted))
    code, env = cli("tone", "demo")
    assert code == ExitCode.OK, env["errors"]
    gen = read_manifest(run_dir)["usage"]["generations"]["1"]
    _, run = _graph(run_dir)
    assert gen["stages"]["tone"]["requests"] == run["model_requests"] == 6
    assert gen["totals"]["input_tokens"] == run["model_input_tokens"] > 0
    assert gen["totals"]["output_tokens"] == run["model_output_tokens"] > 0


def test_rater_order_is_deterministic_and_batches_are_consecutive():
    """Orders depend only on batch, rater and run name; batches are consecutive with a smaller last one
    (Requirements 22.2, 22.3)."""
    items = [ToneItem(f"d{i}", "h", "s") for i in range(10)]
    assert rater_order(items, 1, 1, "demo") == rater_order(items, 1, 1, "demo")
    assert len({tuple(rater_order(items, 1, r, "demo")) for r in (1, 2, 3)}) == 3
    assert rater_order(items, 1, 1, "demo") != rater_order(items, 2, 1, "demo")
    assert [len(b) for b in tone_batches(items, 4)] == [4, 4, 2]
    assert [i for b in tone_batches(items, 4) for i in b] == items
    first = tone.tone_request(1, 1, 1, SUBJECT, items[:4], "demo")
    assert first.request_id == tone.tone_request(1, 1, 1, SUBJECT, items[:4], "demo").request_id
    assert first.request_id.startswith("tone-g0001-0001-r1-h") and len(first.request_id.rsplit("-h")[1]) == 8
    assert first.request_id != tone.tone_request(1, 1, 1, SUBJECT, items[1:5], "demo").request_id


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

IDS = ["a", "b"]


@pytest.mark.parametrize("raw", [
    '{"scores": [{"id": "a", "score": 1}]}',                                                      # missing id
    '{"scores": [{"id": "a", "score": 1}, {"id": "a", "score": 1}, {"id": "b", "score": 0}]}',   # duplicate
    '{"scores": [{"id": "a", "score": 1}, {"id": "b", "score": 0}, {"id": "c", "score": 0}]}',   # extra id
    '{"scores": [{"id": "a", "score": true}, {"id": "b", "score": 0}]}',                          # bool
    '{"scores": [{"id": "a", "score": 3}, {"id": "b", "score": 0}]}',
    '{"scores": [{"id": "a", "score": -3}, {"id": "b", "score": 0}]}',
    '{"scores": [{"id": "a", "score": 1.0}, {"id": "b", "score": 0}]}',                           # float
    'scores: a=1, b=0',                                                                            # not JSON
    '{"scores": [{"id": "a", "score": 1}, {"id": "b", "score": 0}], "note": "x"}',                # extra key
    '{"scores": [{"id": "a", "score": 1, "why": "x"}, {"id": "b", "score": 0}]}',                 # extra entry key
    '[{"id": "a", "score": 1}]',
])
def test_invalid_responses_are_rejected(raw):
    """Every rule of a valid response is checked (Requirement 22.5)."""
    with pytest.raises(ValidationError):
        validate_tone_response(raw, IDS)


def test_valid_response_is_returned_in_batch_order():
    """A valid response gives the pairs in batch order (Requirement 22.5)."""
    raw = '{"scores": [{"id": "b", "score": -2}, {"id": "a", "score": 2}]}'
    assert validate_tone_response(raw, IDS) == [("a", 2), ("b", -2)]


# ---------------------------------------------------------------------------
# Retry and failure
# ---------------------------------------------------------------------------


def test_invalid_then_valid_is_retried_once(tmp_path, monkeypatch, capsys, news_stub):
    """An invalid first answer is retried once and the second answer counts (Requirement 22.5)."""
    run_dir, cli = _make_run(tmp_path, monkeypatch, capsys, news_stub)
    fake = _use(monkeypatch, FakeProvider(lambda r: "not json" if r.attempt == 1 and _base(r.request_id).endswith(
        "0001-r2") else scripted(r)))
    code, env = cli("tone", "demo")
    assert code == ExitCode.OK, env["errors"]
    retried = [r for r in fake.calls if _base(r.request_id) == "tone-g0001-0001-r2"]
    assert [r.attempt for r in retried] == [1, 2]
    folder = run_dir / "model" / "tone"
    rid = retried[0].request_id
    assert json.loads((folder / rid / "meta.json").read_text())["status"] == "invalid"
    assert json.loads((folder / f"{rid}-a2" / "meta.json").read_text())["status"] == "valid"
    rows, _ = _graph(run_dir)
    assert all(r["raters"] == 3 for r in rows)


def test_two_invalid_answers_fail_the_batch_and_keep_other_scores(tmp_path, monkeypatch, capsys, news_stub):
    """Two invalid answers fail that batch and rater: PARTIAL, a failed count, and the batch's documents keep
    the other two raters' scores (Requirements 22.5, 22.6, 22.11)."""
    run_dir, cli = _make_run(tmp_path, monkeypatch, capsys, news_stub)
    _use(monkeypatch, FakeProvider(lambda r: '{"scores": []}' if _base(r.request_id).endswith("0001-r2")
                                   else scripted(r)))
    code, env = cli("tone", "demo")
    assert code == ExitCode.PARTIAL
    assert env["result"]["failed_batches"] == 1
    rows, run = _graph(run_dir)
    assert run["tone_failed_batches"] == 1 and run["tone_rated_by_three"] == 2
    two = [r for r in rows if r["raters"] == 2]
    assert len(two) == 4 and all(r["tone_scores"][1] == MISSING_SCORE for r in two)
    assert read_manifest(run_dir)["generations"]["1"]["stages"]["tone"]["status"] == "partial"


def test_failed_calls_are_logged_on_every_attempt(tmp_path, monkeypatch, capsys, news_stub):
    """A call that raises a model error is logged on both attempts with prompt, input, error and meta, and
    counts as a failed batch on the Run node and in manifest.json (Requirements 20.5-20.9, 22.5)."""
    run_dir, cli = _make_run(tmp_path, monkeypatch, capsys, news_stub)
    _use(monkeypatch, FakeProvider({}))   # no answers: every call raises ModelCallError
    code, env = cli("tone", "demo")
    assert code == ExitCode.PARTIAL and env["result"]["failed_batches"] == 6
    folders = sorted(p for p in (run_dir / "model" / "tone").iterdir() if p.is_dir())
    assert len(folders) == 12
    for folder in folders:
        assert all((folder / n).is_file() for n in ("prompt.txt", "input.json", "error.txt", "meta.json"))
        status = json.loads((folder / "meta.json").read_text(encoding="utf-8"))["status"]
        assert status == ("failed" if folder.name.endswith("-a2") else "error")
    _, run = _graph(run_dir)
    usage = read_manifest(run_dir)["usage"]
    assert run["tone_failed_batches"] == run["model_failed_batches"] == 6
    assert run["model_failed_batches_total"] == usage["cumulative"]["failed_batches"] == 6


# ---------------------------------------------------------------------------
# Agent handoff
# ---------------------------------------------------------------------------


def test_agent_handoff_matches_fake_provider(tmp_path, monkeypatch, capsys, news_stub):
    """The agent provider first exits AWAITING_MODEL with nothing written to the graph; after a scripted agent
    answers every request the graph holds the same values as a fake provider with the same answers
    (Property 20; Requirements 20.2, 22.10, 22.11)."""
    run_dir, cli = _make_run(tmp_path / "agent", monkeypatch, capsys, news_stub)
    before = _graph(run_dir)
    code, env = cli("tone", "demo")
    assert code == ExitCode.AWAITING_MODEL
    pending = env["result"]["pending"]
    assert [_base(p["request_id"]) for p in pending] == [f"tone-g0001-{b:04d}-r{r}" for b in (1, 2)
                                                          for r in (1, 2, 3)]
    assert all(p["prompt"].endswith("prompt.txt") for p in pending)
    assert _graph(run_dir) == before
    code, env = cli("status", "demo")
    assert env["result"]["pending_model_requests"] == 6

    for p in pending:   # the scripted agent
        folder = run_dir / "model" / "tone" / p["request_id"]
        request = ModelRequest(**json.loads((folder / "input.json").read_text(encoding="utf-8")))
        (folder / "response.txt").write_text(scripted(request), encoding="utf-8")
    code, env = cli("tone", "demo")
    assert code == ExitCode.OK, env["errors"]
    agent_rows, agent_run = _graph(run_dir)
    assert cli("status", "demo")[1]["result"]["pending_model_requests"] == 0

    fake_dir, fake_cli = _make_run(tmp_path / "fake", monkeypatch, capsys, news_stub)
    _use(monkeypatch, FakeProvider(scripted))
    assert fake_cli("tone", "demo")[0] == ExitCode.OK
    fake_rows, fake_run = _graph(fake_dir)
    assert agent_rows == fake_rows and _tone_run_props(agent_run) == _tone_run_props(fake_run)


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

score = st.one_of(st.none(), st.integers(-2, 2))


@settings(max_examples=100, deadline=None)
@given(st.lists(st.tuples(score, score, score), min_size=1, max_size=8))
def test_aggregation_bounds(triples):
    """Medians stay within -2..2, the median of three is the middle score, the spread is max minus min, and
    exact agreement never exceeds within-one agreement (Requirements 22.6-22.8)."""
    ids = [f"d{i}" for i in range(len(triples))]
    by_rater = {r: {i: t[r - 1] for i, t in zip(ids, triples) if t[r - 1] is not None} for r in (1, 2, 3)}
    results = aggregate(by_rater, ids)
    for result, triple in zip(results, triples):
        present = sorted(s for s in triple if s is not None)
        assert result.scores == triple and result.raters == len(present)
        if not present:
            assert result.median is None and result.spread is None
            continue
        assert -2 <= result.median <= 2 and result.spread == present[-1] - present[0]
        if len(present) == 3:
            assert result.median == present[1]
    agree = agreement(results)
    if agree.rated_by_three == 0:
        assert math.isnan(agree.exact) and math.isnan(agree.within_one)
    else:
        assert 0 <= agree.exact <= agree.within_one <= 1


# ---------------------------------------------------------------------------
# Plan and approval
# ---------------------------------------------------------------------------


def test_plan_makes_no_call(tmp_path, monkeypatch, capsys, news_stub):
    """--plan shows three requests per batch with estimated tokens, makes no call and records nothing
    (Requirement 20.3)."""
    run_dir, cli = _make_run(tmp_path, monkeypatch, capsys, news_stub)
    fake = _use(monkeypatch, FakeProvider(scripted))
    code, env = cli("tone", "demo", "--plan")
    assert code == ExitCode.OK, env["errors"]
    assert env["result"]["plan"]["requests"] == 6 and env["result"]["plan"]["input_tokens"] > 0
    assert fake.calls == [] and not (run_dir / "model").exists()
    assert "tone" not in read_manifest(run_dir)["generations"]["1"]["stages"]


def test_paid_provider_without_approval_is_refused(tmp_path, monkeypatch, capsys, news_stub):
    """A paid provider without --approve-model-calls exits NOT_APPROVED before any call; with it the stage
    runs (Requirement 20.3)."""
    run_dir, cli = _make_run(tmp_path, monkeypatch, capsys, news_stub)
    fake = FakeProvider(scripted)
    fake.paid = True
    _use(monkeypatch, fake)
    code, _ = cli("tone", "demo")
    assert code == ExitCode.NOT_APPROVED
    assert fake.calls == [] and "tone" not in read_manifest(run_dir)["generations"]["1"]["stages"]
    code, env = cli("tone", "demo", "--approve-model-calls")
    assert code == ExitCode.OK, env["errors"]
    assert len(fake.calls) == 6
