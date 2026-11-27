"""Language rules and the ``language`` subcommand (Requirements 25.1-25.10)."""

from __future__ import annotations

import importlib.metadata
import json

import pytest

from tracehound.analyse import language
from tracehound.analyse.language import (
    classify_framing,
    count_loaded,
    load_lexicons,
    unnamed_matches,
)
from tracehound.cli import main
from tracehound.config import Subject
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.model import provider as provider_module
from tracehound.model.provider import FakeProvider, quoted_items
from tracehound.runs import graph_path, read_manifest
from tests.fakes.adapter import FAKE_ANALYSES, FakeAdapter, FakeRecord
from tests.unit.analyse.test_citations import PROFILE_TOML

LEX = load_lexicons()
SUBJECT = "Harbour Board"
LABEL = "chair resignation"
PATTERNS = Subject(SUBJECT).patterns()


@pytest.mark.parametrize("sentence, expected", [
    ("The Harbour Board chair denied the resignation, the board said.", "denied"),      # denied beats hedged
    ("There is no evidence of a resignation, according to the board.", "denied"),
    ("The chair reportedly resigned on Monday.", "hedged"),
    ("The chair resigned, according to the minutes.", "hedged"),
    ("Resignation row: Harbour Board chair resigned.", "label"),                          # leading tag
    ("The board called it \"a sudden resignation by the chair\".", "hedged"),            # quoted span
    ("Harbour Board chair's resignation", "label"),                                       # possessive, no verb
    ("The resignation row at the Harbour Board", "label"),                                # modifier, no verb
    ("Chair resignation - Harbour Board", "label"),                                       # tag with a dash
    ("The Harbour Board chair resigned on Monday.", "asserted"),
    ("The chair has stepped down after the resignation vote.", "asserted"),
    ("Harbour Board weather update", "asserted"),                                         # no claim word
    ("The mayor denied any wrongdoing on Monday.", "asserted"),                           # denial off subject
    ("The court dismissed the chair resignation appeal.", "asserted"),                    # dismissed is no cue
])
def test_classify_framing(sentence, expected):
    """Denied beats hedged, hedged beats label and asserted, label needs a claim word with no finite verb or a
    leading tag; a denial cue counts only when the sentence names the subject or the claim (Requirements
    25.1-25.4)."""
    assert classify_framing(sentence, LABEL, LEX, PATTERNS) == expected


def test_loaded_words_every_match_and_run_additions():
    """Every word-bounded match of a loaded word counts; run.toml words are added to the shipped list
    (Requirement 25.3)."""
    sentences = ["A bombshell, a real BOMBSHELL, in the downfall.", "Another bombshell.", "Nothing here."]
    assert count_loaded(sentences, LEX) == {"bombshell": 3, "downfall": 1}
    lex = load_lexicons(["Fiasco", "bombshell"])
    assert lex.loaded_words.count("bombshell") == 1 and "fiasco" in lex.loaded_words
    assert count_loaded(["A fiasco."], lex) == {"fiasco": 1} and count_loaded(["A fiasco."], LEX) == {}
    assert lex.sha256 != LEX.sha256


def test_unnamed_sources_do_not_overlap():
    """Unnamed-source phrases match word-bounded and without overlap, longest first (Requirement 25.4)."""
    text = "A source close to the chair spoke. Insiders agreed. People familiar with it, sources said. Insidersx."
    found = [m.group(0).lower() for m in unnamed_matches(text, LEX)]
    assert found == ["a source close to", "insiders", "people familiar with", "sources said"]


# ---------------------------------------------------------------------------
# The stage
# ---------------------------------------------------------------------------


class LanguageStubAdapter(FakeAdapter):
    """The fake adapter under domain ``news``, allowing the language analysis."""

    domain = "news"
    analyses = FAKE_ANALYSES | {"language"}


def _registry(monkeypatch, value):
    from tracehound.adapters import base  # noqa: PLC0415

    base.reset_registry()
    point = importlib.metadata.EntryPoint(name="fake", value=value, group=base.ENTRY_POINT_GROUP)
    loaded = base.load_registry([point])
    assert not loaded.rejected
    monkeypatch.setattr(base, "_current", loaded)
    return loaded.adapters["fake"]


@pytest.fixture
def news_stub(monkeypatch):
    from tracehound.adapters import base  # noqa: PLC0415

    yield _registry(monkeypatch, "tests.unit.analyse.test_language:LanguageStubAdapter")
    base.reset_registry()


def filler(tag):
    return " ".join(f"{tag}{i} word{tag}{i}" for i in range(60))


RECORDS = [
    FakeRecord("alpha", "https://alpha.test/n/1", "Harbour Board chair resignation", "2025-03-02",
               f"The Harbour Board chair resigned in a bombshell move. {filler('a')}. Insiders said it was "
               "expected. A source close to the board agreed."),
    FakeRecord("beta", "https://beta.test/n/1", "Harbour Board chair resignation", "2025-03-03",
               f"The Harbour Board chair reportedly resigned after a bombshell vote. {filler('b')}. People "
               "familiar with the vote spoke."),
    FakeRecord("beta", "https://beta.test/n/2", "Harbour Board chair resignation", "2025-03-04",
               f"The Harbour Board denied the chair resignation. {filler('c')}."),
]


def name_claims(request):
    return json.dumps({"claims": [{"group_id": i["group_id"], "is_claim": True, "label": LABEL}
                                  for i in quoted_items(request.user)]})


def make_run(root, monkeypatch, capsys, adapter, extra_toml=""):
    """A collected run ``demo`` with claims named by a fake model."""
    sources = root / "sources"
    sources.mkdir(parents=True)
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    (root / "base.toml").write_text(extra_toml, encoding="utf-8")
    monkeypatch.chdir(root)
    adapter.load(RECORDS)
    runs = root / "runs"

    def cli(*argv):
        code = main(["--json", "--runs-dir", str(runs), *argv])
        return code, json.loads(capsys.readouterr().out)

    code, env = cli("init", "demo", "--from-config", str(root / "base.toml"), "--adapter", "fake", "--topic", "t",
                    "--subject", SUBJECT, "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha,beta")
    assert code == ExitCode.OK, env["errors"]
    for stage in ("collect", "claims"):
        if stage == "claims":
            monkeypatch.setattr(provider_module, "make_provider", lambda settings, run_dir: FakeProvider(name_claims))
        code, env = cli(stage, "demo", *(["--offline"] if stage == "collect" else []))
        assert code == ExitCode.OK, env["errors"]
    return runs / "demo", cli


def graph(run_dir):
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        return store.read("graph_nodes"), store.read("graph_relationships")
    finally:
        store.close()


def test_language_end_to_end_and_rerun(tmp_path, monkeypatch, capsys, news_stub):
    """`language` sets how and framing counts on every CARRIES edge and loaded-word and unnamed-source counts on
    every counted document; a rerun leaves the graph unchanged (Requirements 25.1-25.10)."""
    run_dir, cli = make_run(tmp_path, monkeypatch, capsys, news_stub, '[language]\nloaded_words = ["vote"]\n')
    code, env = cli("language", "demo")
    assert code == ExitCode.OK, env["errors"]
    nodes, rels = graph(run_dir)
    carries = [r for r in rels if r["type"] == "CARRIES"]
    assert carries and env["result"]["carries"] == len(carries)
    for r in carries:
        p = r["properties"]
        assert p["how"] in language.FRAMINGS
        assert sum(p[f] for f in language.FRAMINGS) == len(p["sentence_indexes"])
    assert sum(env["result"]["framing"].values()) == len(carries)
    docs = {dict(n["properties"])["url"]: dict(n["properties"]) for n in nodes if n["label"] == "Document"}
    a, b1, b2 = (docs[r.url] for r in RECORDS)
    assert json.loads(a["loaded_words"]) == {"bombshell": 1} and a["unnamed_sources"] == 2
    assert json.loads(b1["loaded_words"]) == {"bombshell": 1, "vote": 1} and b1["loaded_words_total"] == 2
    assert b1["unnamed_sources"] == 1 and b2["loaded_words_total"] == 0 and b2["unnamed_sources"] == 0
    assert (env["result"]["documents_with_loaded_words"], env["result"]["documents_with_unnamed_sources"]) == (2, 2)
    run = next(dict(n["properties"]) for n in nodes if n["label"] == "Run")
    assert "language" in run["analyses_ran"] and run["lexicon_sha256"]

    before = graph(run_dir)
    code, _ = cli("language", "demo")
    assert code == ExitCode.OK and graph(run_dir) == before


def test_language_is_skipped_outside_news_and_posts(tmp_path, monkeypatch, capsys, fake_adapter):
    """For the fake domain the stage is skipped with the reason and writes nothing (Requirements 1.15, 6.2)."""
    run_dir, cli = make_run(tmp_path, monkeypatch, capsys, fake_adapter)
    before = graph(run_dir)
    code, env = cli("language", "demo")
    assert code == ExitCode.OK and env["result"]["skipped"] is True
    assert "language applies to files, news and posts" in env["result"]["reason"]
    after_nodes, after_rels = graph(run_dir)
    assert after_rels == before[1]
    assert read_manifest(run_dir)["generations"]["1"]["stages"]["language"]["status"] == "skipped"


def test_language_needs_claims(tmp_path, monkeypatch, capsys, news_stub):
    """Running language before claims is refused with USAGE (Requirement 25.9)."""
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "alpha.toml").write_text(PROFILE_TOML.format(key="alpha"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    news_stub.load(RECORDS[:1])
    runs = tmp_path / "runs"
    argv = ["--json", "--runs-dir", str(runs)]
    assert main([*argv, "init", "demo", "--adapter", "fake", "--topic", "t", "--subject", SUBJECT, "--start",
                 "2025-03-01", "--end", "2025-03-31", "--sources", "alpha"]) == ExitCode.OK
    capsys.readouterr()
    assert main([*argv, "language", "demo"]) == ExitCode.USAGE
    assert "claims" in json.loads(capsys.readouterr().out)["errors"][0]["message"]
