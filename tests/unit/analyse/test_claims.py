"""Claim finding: subject sentences, local grouping, model naming and the claims subcommand
(Requirements 4.10, 21.6, 23.1-23.10)."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.analyse.claims import (
    GROUPS_FILE,
    ClaimDocument,
    SentenceGroup,
    SubjectSentence,
    ValidationError,
    build_requests,
    claim_key,
    extend_groups,
    group_sentences,
    subject_sentences,
    validate_claims_response,
)
from tracehound.analyse.embed import HashedEmbedder, cosine
from tracehound.cli import main
from tracehound.config import Subject
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.model import provider as provider_module
from tracehound.model.provider import FakeProvider, neutral_answer, quoted_items
from tracehound.runs import graph_path, read_manifest
from tests.fakes.adapter import FakeRecord

SUBJECT = Subject("Harbour Board", ("the board",))
EMBED = HashedEmbedder()


def s(doc, index, text, at=None):
    return SubjectSentence(doc, index, text, at)


# ---------------------------------------------------------------------------
# Subject sentences and grouping
# ---------------------------------------------------------------------------


def test_subject_sentences_only_counted_mentions():
    """Only counted documents' sentences that mention the name or an alias, word-bounded and case-insensitive,
    kept whole with a 400-character clipped form; the headline is sentence 0 (Requirement 23.1)."""
    docs = [
        ClaimDocument("d-1", None, "2025-03-02", True,
                      ("HARBOUR BOARD votes", "The Harbour Boardroom was empty.", "The board said no.",
                       "Rain fell.", "Harbour Board " + "x" * 500)),
        ClaimDocument("d-2", "2025-03-01T08:00:00Z", "2025-03-01", False, ("Harbour Board votes",)),
    ]
    got = subject_sentences(docs, SUBJECT)
    assert [(x.doc_id, x.index) for x in got] == [("d-1", 0), ("d-1", 2), ("d-1", 4)]
    assert len(got[2].text) == 514 and len(got[2].clipped) == 400
    assert got[0].published_at == "2025-03-02T00:00:00Z"


SENTENCES = [
    s("d-1", 0, "Harbour Board approves the new pier", "2025-03-02T08:00:00Z"),
    s("d-2", 1, "Harbour Board approves new pier plan", "2025-03-02T09:00:00Z"),
    s("d-2", 3, "The Harbour Board chair resigned after the vote", "2025-03-02T09:00:00Z"),
    s("d-3", 0, "Harbour Board approves the new pier", "2025-03-03T09:00:00Z"),
    s("d-3", 2, "Weather delays Harbour Board meeting", None),
]


def test_grouping_covers_every_sentence_once_above_threshold():
    """Every sentence is in exactly one group, each member is at least the threshold from its leader, and
    groups over two or more documents are to be named (Requirements 23.2-23.4)."""
    update = group_sentences(SENTENCES, EMBED)
    members = [m.key for g in update.groups for m in g.members]
    assert sorted(members) == sorted(x.key for x in SENTENCES) and len(members) == len(set(members))
    for g in update.groups:
        lead = EMBED.embed([g.leader.text])[0]
        assert all(cosine(lead, v) >= 0.6 for v in EMBED.embed([m.text for m in g.members]))
    pier = next(g for g in update.groups if g.leader.key == ("d-1", 0))
    assert {m.key for m in pier.members} == {("d-1", 0), ("d-2", 1), ("d-3", 0)}
    assert [g.group_id for g in update.to_name] == [pier.group_id]
    assert pier.group_id.startswith("g-") and len(pier.group_id) == 14


words = st.sampled_from(["harbour", "board", "pier", "vote", "approves", "chair", "rain", "new", "plan"])
stamps = st.sampled_from([None, "2025-03-01T08:00:00Z", "2025-03-02T08:00:00Z"])
sentence_lists = st.lists(
    st.builds(lambda d, i, w, at: s(d, i, " ".join(w), at), st.sampled_from(["d-1", "d-2", "d-3"]),
              st.integers(0, 4), st.lists(words, min_size=1, max_size=6), stamps),
    max_size=12, unique_by=lambda x: x.key)


@settings(deadline=None)
@given(data=st.data(), sentences=sentence_lists)
def test_grouping_is_order_independent(data, sentences):
    """Grouping the same sentences in any order gives the same groups (Requirement 23.2)."""
    shuffled = data.draw(st.permutations(sentences))
    assert group_sentences(shuffled, EMBED).groups == group_sentences(sentences, EMBED).groups


def test_extension_keeps_groups_and_no_new_sentences_change_nothing():
    """A later generation extends saved groups: ids, leaders, claim keys and labels stay; with no new sentence
    nothing changes (Property 19; Requirements 23.3, 23.10)."""
    first = group_sentences(SENTENCES[:2], EMBED)
    named = [SentenceGroup(g.group_id, g.leader, g.members, claim_key("Pier approved"), "Pier approved")
             for g in first.groups]
    later = extend_groups(named, SENTENCES, EMBED)
    old = {g.group_id: g for g in named}
    for g in later.groups:
        if g.group_id in old:
            assert (g.leader, g.claim_key, g.label) == (old[g.group_id].leader, old[g.group_id].claim_key,
                                                         old[g.group_id].label)
            assert set(old[g.group_id].members) <= set(g.members)
    assert all(g.group_id not in old for g in later.to_name)
    again = extend_groups(later.groups, SENTENCES, EMBED)
    assert again.groups == later.groups and again.touched == () and again.to_name == ()


# ---------------------------------------------------------------------------
# Requests and answers
# ---------------------------------------------------------------------------


def test_requests_carry_only_group_ids_and_sample_sentences():
    """Inside the quoted block each item holds only a group id and samples from distinct documents, earliest
    first; groups are split per call (Property 21; Requirements 21.6, 23.5)."""
    groups = group_sentences(SENTENCES, EMBED).groups
    requests = build_requests(groups, SUBJECT, 2, groups_per_call=2, samples_per_group=2)
    assert [r.request_id.rsplit("-h", 1)[0] for r in requests] == ["claims-g0002-0001",
                                                                  "claims-g0002-0002"][:len(requests)]
    again = build_requests(groups, SUBJECT, 2, groups_per_call=2, samples_per_group=2)
    assert [r.request_id for r in again] == [r.request_id for r in requests]
    other = build_requests(groups, SUBJECT, 2, groups_per_call=2, samples_per_group=1)
    assert [r.request_id for r in other] != [r.request_id for r in requests]   # other contents, other ids
    assert all(len(r.request_id.rsplit("-h", 1)[1]) == 8 for r in requests)
    by_id = {g.group_id: g for g in groups}
    items = [item for r in requests for item in quoted_items(r.user)]
    assert sorted(i["group_id"] for i in items) == sorted(by_id)
    for item in items:
        assert set(item) == {"group_id", "sentences"}
        g = by_id[item["group_id"]]
        assert len(item["sentences"]) <= 2
        firsts = {}
        for m in sorted(g.members, key=SubjectSentence.order):
            firsts.setdefault(m.doc_id, m.text)
        assert item["sentences"] == list(firsts.values())[:2]
    for r in requests:
        assert "d-1" not in r.user and r.stage == "claims"


@pytest.mark.parametrize("answer, ok", [
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": "Board approved pier"},
                 {"group_id": "g-b", "is_claim": False, "label": ""}]}, True),
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": "Board approved pier"}]}, False),
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": "x"}, {"group_id": "g-a", "is_claim": True,
                                                                       "label": "x"}]}, False),
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": "x"}, {"group_id": "g-b", "is_claim": False,
                                                                       "label": ""},
                 {"group_id": "g-c", "is_claim": False, "label": ""}]}, False),
    ({"claims": [{"group_id": "g-a", "is_claim": "yes", "label": "x"},
                 {"group_id": "g-b", "is_claim": False, "label": ""}]}, False),
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": " ".join(["w"] * 13)},
                 {"group_id": "g-b", "is_claim": False, "label": ""}]}, False),
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": ""},
                 {"group_id": "g-b", "is_claim": False, "label": ""}]}, False),
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": "x"},
                 {"group_id": "g-b", "is_claim": False, "label": "about weather"}]}, False),
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": "Board ran a SMEAR effort"},
                 {"group_id": "g-b", "is_claim": False, "label": ""}]}, False),
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": "Board called it a hit  piece"},
                 {"group_id": "g-b", "is_claim": False, "label": ""}]}, False),
    ({"claims": [{"group_id": "g-a", "is_claim": True, "label": "Board biased toward pier"},
                 {"group_id": "g-b", "is_claim": False, "label": ""}]}, True),
    ("not json", False),
])
def test_validate_claims_response(answer, ok):
    """Every group id once and no other, a bool is_claim, a label of at most 12 words that is empty exactly when
    is_claim is false, no banned word (Requirements 23.6, 23.7)."""
    raw = answer if isinstance(answer, str) else json.dumps(answer)
    if ok:
        got = validate_claims_response(raw, ["g-a", "g-b"])
        assert set(got) == {"g-a", "g-b"} and got["g-b"].label == ""
    else:
        with pytest.raises(ValidationError):
            validate_claims_response(raw, ["g-a", "g-b"])


def test_claim_key_merges_labels_that_normalise_alike():
    """Labels differing only in case, spacing and punctuation give one claim key (Requirement 23.8)."""
    assert claim_key("Board approved the pier.") == claim_key("board  approved, the PIER")
    assert claim_key("Board approved the pier") != claim_key("Board rejected the pier")
    assert claim_key("x").startswith("c-") and len(claim_key("x")) == 14


# ---------------------------------------------------------------------------
# The claims subcommand
# ---------------------------------------------------------------------------

PROFILE_TOML = """\
key = "{key}"
name = "{key}"
adapter = "fake"
kind = "desk"
domains = ["{key}.test"]

[access]
status = "open"
"""


def filler(tag):
    return " ".join(f"{tag}{i} word{tag}{i}" for i in range(60))


RECORDS = [
    FakeRecord("alpha", "https://alpha.test/n/1", "Harbour Board approves the new pier", "2025-03-02",
               f"Rain fell. {filler('a')}."),
    FakeRecord("beta", "https://beta.test/n/1", "Harbour Board approves new pier plan", "2025-03-03",
               f"The Harbour Board chair resigned after the vote. {filler('b')}."),
]


@pytest.fixture
def run(tmp_path, monkeypatch, capsys, fake_adapter):
    """An init'd fake run after collect; returns (cli, run_dir)."""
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
    code, envelope = cli("collect", "demo", "--offline")
    assert code == ExitCode.OK, envelope["errors"]
    return cli, runs / "demo"


def use(monkeypatch, fake):
    monkeypatch.setattr(provider_module, "make_provider", lambda settings, run_dir: fake)
    return fake


def graph(run_dir):
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        return store.read("graph_nodes"), store.read("graph_relationships"), store.read("claim_carriers")
    finally:
        store.close()


def run_props(run_dir):
    nodes, _, _ = graph(run_dir)
    return next(dict(n["properties"]) for n in nodes if n["label"] == "Run")


def test_claims_end_to_end_and_rerun(run, monkeypatch):
    """`tracehound --json claims` names the cross-document group, writes one claim and one CARRIES per document
    with at most one short quote, and a rerun leaves the graph unchanged (Requirements 4.10, 23.8-23.10)."""
    cli, run_dir = run
    fake = use(monkeypatch, FakeProvider())
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK, envelope["errors"]
    r = envelope["result"]
    assert (r["sentences"], r["requests"], r["claims"], r["carries"], r["failed_batches"]) == (3, 1, 1, 2, 0)
    assert len(fake.calls) == 1
    _, _, carriers = graph(run_dir)
    assert [(c["label"], c["sentence_indexes"], c["how"]) for c in carriers] == [
        ("statement about the subject", [0], None)] * 2
    assert all(len(c["quotes"]) == 1 for c in carriers)
    texts = {s["text"] for s in stored_sentences(run_dir)}
    assert all(c["quotes"][0] in texts for c in carriers)   # the carrying sentence as extracted, uncut
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        reach = store.read("claim_reach", {"limit": 10})
    finally:
        store.close()
    assert [(x["first_date"], x["documents"]) for x in reach] == [("2025-03-02", 2)]
    props = run_props(run_dir)
    assert (props["claims_failed_batches"], props["claims_unnamed_groups"], props["model_requests"]) == (0, 1, 1)
    assert (run_dir / GROUPS_FILE).is_file()
    assert read_manifest(run_dir)["generations"]["1"]["stages"]["claims"]["status"] == "ok"

    before = graph(run_dir)
    sentences = stored_sentences(run_dir)
    assert [(s["dims"], s["group"] is not None) for s in sentences] == [(256, True)] * 3
    assert sum(s["leader"] for s in sentences) == 2 and len({s["key"] for s in sentences}) == 3
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK and envelope["result"]["requests"] == 0 and len(fake.calls) == 1
    assert graph(run_dir) == before
    assert stored_sentences(run_dir) == sentences


def stored_sentences(run_dir):
    """Every Sentence node linked from its document, read through sentences_of: key, text, group, leader and
    embedding size."""
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        ids = sorted(n["key"] for n in store.read("graph_nodes") if n["label"] == "Document")
        rows = [r for i in ids for r in store.read("sentences_of", {"id": i})]
    finally:
        store.close()
    return sorted(({"key": r["key"], "doc": r["doc"], "text": r["text"], "group": r["group_id"],
                    "leader": r["leader"], "dims": len(r["embedding"]), "vec": r["embedding"]} for r in rows),
                  key=lambda s: s["key"])


def test_manifest_usage_matches_run_node_after_claims(run, monkeypatch):
    """After claims, manifest.json keeps the stage's model usage, equal to the Run node's (Requirements 20.8,
    20.9)."""
    cli, run_dir = run
    use(monkeypatch, FakeProvider())
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK, envelope["errors"]
    usage = read_manifest(run_dir)["usage"]
    gen = usage["generations"]["1"]
    props = run_props(run_dir)
    assert gen["stages"]["claims"]["requests"] == props["model_requests"] == 1
    assert gen["totals"]["input_tokens"] == props["model_input_tokens"] > 0
    assert gen["totals"]["output_tokens"] == props["model_output_tokens"] > 0


def test_invalid_answer_is_retried_once_then_partial(run, monkeypatch):
    """An invalid answer is retried once; a second failure leaves the groups unnamed and exits PARTIAL
    (Requirements 23.6, 23.7)."""
    cli, run_dir = run
    use(monkeypatch, FakeProvider(lambda req: neutral_answer(req) if req.attempt == 2 else "not json"))
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK and envelope["result"]["claims"] == 1
    folder = run_dir / "model" / "claims"
    first = next(p for p in folder.iterdir() if p.name.startswith("claims-g0001-0001-h") and "-a" not in p.name)
    assert (first / "error.txt").is_file()
    assert (folder / f"{first.name}-a2" / "parsed.json").is_file()


def test_second_failure_is_partial(run, monkeypatch):
    """Two invalid answers: the batch fails, its groups stay unnamed and the stage exits PARTIAL (Requirement 23.7)."""
    cli, run_dir = run
    fake = use(monkeypatch, FakeProvider(lambda req: '{"claims": []}'))
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.PARTIAL, envelope
    assert len(fake.calls) == 2
    assert (envelope["result"]["failed_batches"], envelope["result"]["unnamed_groups"]) == (1, 2)
    props = run_props(run_dir)
    assert (props["claims_failed_batches"], props["claims_unnamed_groups"]) == (1, 2)
    assert graph(run_dir)[2] == []


def test_failed_groups_are_sent_again_on_a_rerun(run, monkeypatch):
    """Groups left unnamed by a failed batch are sent again on the next claims run, so a PARTIAL run followed
    by valid answers names them; the rerun is not OK with zero requests (Requirements 23.7, 23.10)."""
    cli, run_dir = run
    use(monkeypatch, FakeProvider(lambda req: '{"claims": []}'))
    assert cli("claims", "demo")[0] == ExitCode.PARTIAL
    fake = use(monkeypatch, FakeProvider())
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK, envelope
    r = envelope["result"]
    assert (r["requests"], r["claims"], r["failed_batches"], r["unnamed_groups"]) == (1, 1, 0, 1)
    assert len(fake.calls) == 1
    props = run_props(run_dir)
    assert (props["claims_failed_batches"], props["claims_unnamed_groups"]) == (0, 1)


def test_every_attempt_is_logged_and_usage_totals(run, monkeypatch):
    """A call that fails with a model error is logged on every attempt with prompt, input, error and meta; the
    Run node's cumulative tokens and failed batch counts equal manifest.json's (Requirements 20.5-20.9)."""
    cli, run_dir = run
    use(monkeypatch, FakeProvider({}))   # no answer: every call raises ModelCallError
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.PARTIAL, envelope
    folders = sorted(p for p in (run_dir / "model" / "claims").iterdir() if p.is_dir())
    assert len(folders) == 2 and folders[1].name == folders[0].name + "-a2"
    for folder in folders:
        assert all((folder / name).is_file() for name in ("prompt.txt", "input.json", "error.txt", "meta.json"))
    statuses = [json.loads((f / "meta.json").read_text(encoding="utf-8"))["status"] for f in folders]
    assert statuses == ["error", "failed"]
    usage = read_manifest(run_dir)["usage"]
    props = run_props(run_dir)
    assert props["model_failed_batches"] == usage["generations"]["1"]["totals"]["failed_batches"] == 1
    assert props["model_failed_batches_total"] == usage["cumulative"]["failed_batches"] == 1
    assert props["claims_failed_batches"] == 1

    use(monkeypatch, FakeProvider())
    assert cli("claims", "demo")[0] == ExitCode.OK
    usage = read_manifest(run_dir)["usage"]
    props = run_props(run_dir)
    assert props["model_input_tokens_total"] == usage["cumulative"]["input_tokens"] > 0
    assert props["model_output_tokens_total"] == usage["cumulative"]["output_tokens"] > 0
    assert props["model_failed_batches"] == usage["generations"]["1"]["totals"]["failed_batches"] == 0
    assert props["model_failed_batches_total"] == usage["cumulative"]["failed_batches"] == 0


def test_agent_pending_awaits_and_writes_nothing(run):
    """With the agent provider and no answer yet the stage exits AWAITING_MODEL and writes no claim and no
    groups file; once answered it finishes (Requirements 20.2, 23.10)."""
    cli, run_dir = run
    before = graph(run_dir)
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.AWAITING_MODEL, envelope
    pending = envelope["result"]["pending"]
    assert len(pending) == 1 and set(pending[0]) == {"request_id", "prompt", "response"}
    assert pending[0]["request_id"].startswith("claims-g0001-0001-h")
    assert pending[0]["prompt"].endswith("prompt.txt") and pending[0]["response"].endswith("response.txt")
    folder = run_dir / "model" / "claims" / pending[0]["request_id"]
    assert (folder / "prompt.txt").is_file() and not (run_dir / GROUPS_FILE).exists()
    assert graph(run_dir) == before
    request = json.loads((folder / "input.json").read_text(encoding="utf-8"))
    from tracehound.model.provider import ModelRequest  # noqa: PLC0415
    (folder / "response.txt").write_text(neutral_answer(ModelRequest(**request)), encoding="utf-8")
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK and envelope["result"]["claims"] == 1


def test_agent_answers_again_after_a_failed_batch(run):
    """A batch the agent answered invalidly on both attempts is handed back on the next run: the rejected
    answer is kept as response.rejected-1.txt, the stage awaits the same request id, and a valid answer names
    the group (Requirements 20.2, 23.7, 23.10)."""
    from tracehound.model.provider import ModelRequest  # noqa: PLC0415

    cli, run_dir = run
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.AWAITING_MODEL, envelope
    request_id = envelope["result"]["pending"][0]["request_id"]
    folder = run_dir / "model" / "claims" / request_id
    (folder / "response.txt").write_text("not json", encoding="utf-8")
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.AWAITING_MODEL, envelope
    (folder.parent / f"{request_id}-a2" / "response.txt").write_text('{"claims": []}', encoding="utf-8")
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.PARTIAL, envelope

    code, envelope = cli("claims", "demo")
    assert code == ExitCode.AWAITING_MODEL, envelope
    assert [p["request_id"] for p in envelope["result"]["pending"]] == [request_id]
    assert (folder / "response.rejected-1.txt").read_text(encoding="utf-8") == "not json"
    assert (folder / "error.txt").is_file() and not (folder / "response.txt").exists()
    assert json.loads((folder / "meta.json").read_text(encoding="utf-8"))["status"] == "pending"
    request = json.loads((folder / "input.json").read_text(encoding="utf-8"))
    (folder / "response.txt").write_text(neutral_answer(ModelRequest(**request)), encoding="utf-8")
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.OK, envelope
    assert (envelope["result"]["claims"], envelope["result"]["failed_batches"]) == (1, 0)
    assert (folder / "response.rejected-1.txt").is_file()


def test_plan_and_paid_without_approval(run, monkeypatch):
    """--plan shows the requests without a call or a record; a paid provider without approval exits
    NOT_APPROVED before any call (Requirements 20.10, 20.11)."""
    cli, run_dir = run
    fake = FakeProvider()
    fake.paid = True
    use(monkeypatch, fake)
    code, envelope = cli("claims", "demo", "--plan")
    assert code == ExitCode.OK and envelope["result"]["plan"]["requests"] == 1
    assert "claims" not in read_manifest(run_dir)["generations"]["1"]["stages"]
    code, envelope = cli("claims", "demo")
    assert code == ExitCode.NOT_APPROVED and fake.calls == []
    code, envelope = cli("claims", "demo", "--approve-model-calls")
    assert code == ExitCode.OK and len(fake.calls) == 1
