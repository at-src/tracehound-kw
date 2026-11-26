"""The citation core and the cite subcommand (Requirements 4.3, 4.8, 9.11, 13.3, 17.1-17.10)."""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass

import pytest

from tracehound.adapters.base import CitationContext
from tracehound.analyse.citations import Citation, SourceNameMatcher, find_all_citations
from tracehound.cli import main
from tracehound.collect.records import doc_id
from tracehound.config import CitedSourceName, PrimarySettings, load_run_config, write_run_config
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.profiles import AccessNotes, SourceProfile
from tracehound.runs import graph_path, read_manifest
from tests.fakes.adapter import FakeRecord


def profile(key: str) -> SourceProfile:
    return SourceProfile(key=key, name=key.title(), adapter="fake", kind="desk", region=None,
                         domains=(f"{key}.test",), aliases=(), access=AccessNotes("open"))


PROFILES = {"alpha": profile("alpha"), "beta": profile("beta")}
CITED = (CitedSourceName("registry", "Registry Office", (), ("registry.test",), "agency"),)


@dataclass(frozen=True)
class Doc:
    id: str
    source: str
    date: str | None


class StubAdapter:
    """Returns the raw citations it holds per document id."""

    def __init__(self, raws):
        self.raws = raws

    def find_citations(self, doc, ctx):  # noqa: ARG002
        return self.raws.get(doc.id, [])

    def cited_documents(self, citations, fetcher):  # noqa: ARG002
        return []


A, B = Doc("d-a", "alpha", "2025-03-02"), Doc("d-b", "beta", "2025-03-05")
CORPUS = {"https://alpha.test/a": "d-a", "https://alpha.test/a-copy": "d-a", "https://beta.test/b": "d-b",
          "https://beta.test/b-copy": "d-b"}


def ctx() -> CitationContext:
    return CitationContext(corpus_by_url=CORPUS, corpus_by_external_id={"doi:10.1/b": "d-b"}, profiles=PROFILES,
                           cited_sources=CITED, primary=PrimarySettings(domains=("gov.test",)),
                           matcher=SourceNameMatcher(PROFILES, CITED, ()))


def link(href, index=None, kind="link", external_id=None):
    return Citation(from_id="d-a", to_document=None, to_source=None, kind=kind, resolution="url", evidence=href or "",
                    href=href, external_id=external_id, sentence_index=index)


def credit(key, index, kind="credit", evidence="according to X"):
    return Citation(from_id="d-a", to_document=None, to_source=key, kind=kind, resolution="name", evidence=evidence,
                    sentence_index=index)


PRIMARY = "https://gov.test/filing"


@pytest.mark.parametrize("raw, expected", [
    (link("https://beta.test/b"), ("d-b", None, "url", True)),
    (link("https://beta.test/b-copy"), ("d-b", None, "url", True)),
    (link(None, kind="reference", external_id="doi:10.1/b"), ("d-b", None, "external_id", True)),
    (link(PRIMARY), (doc_id(PRIMARY), None, "url", False)),
    (link("https://www.beta.test/not-collected"), (None, "beta", "domain", False)),
    (link("https://registry.test/page"), (None, "registry", "domain", False)),
    (link("https://m.other.test/page"), (None, "site_other_test", "host", False)),
    (credit("registry", 3), (None, "registry", "name", False)),
    (link("https://alpha.test/a-copy"), None),          # the document itself
    (link("https://alpha.test/elsewhere"), None),       # its own source by domain
    (credit("alpha", 1), None),                         # its own source by name
])
def test_each_resolution_branch(raw, expected):
    """Links resolve by URL or copy URL, external id, primary domain, source domain or host; self-citations and
    own-source citations are dropped (Requirements 17.1, 17.6-17.9, 9.11)."""
    batch = find_all_citations([A, B], StubAdapter({"d-a": [raw]}), ctx(), target_dates={"d-b": "2025-03-05"})
    got = [(c.to_document, c.to_source, c.resolution, c.later) for c in batch.citations]
    assert got == ([] if expected is None else [expected])
    if expected is not None and expected[0] == doc_id(PRIMARY):
        assert [(d.canonical_url, d.type, d.status) for d in batch.cited_documents] == [
            (PRIMARY, "primary", "reference")]
    if expected is not None and expected[1] == "site_other_test":
        assert batch.new_sources[0]["kind"] == "site" and batch.new_sources[0]["in_corpus"] is False


def test_one_edge_per_target_and_kind():
    """Repeats of the same (document, target, kind) make one edge with a count, merged sorted sentence indexes
    and the first evidence; another kind is another edge (Requirements 17.10, 13.3)."""
    raws = [link("https://beta.test/b", 4), link("https://beta.test/b-copy", 2), link("https://beta.test/b", 4),
            credit("beta", 5, evidence="according to Beta"), credit("beta", 1, evidence="Beta said"),
            credit("beta", 6, kind="first_credit", evidence="first reported by Beta")]
    batch = find_all_citations([B, A], StubAdapter({"d-a": raws}), ctx())
    rows = [(c.to_document, c.to_source, c.kind, c.count, c.sentence_indexes, c.evidence) for c in batch.citations]
    assert rows == [
        (None, "beta", "credit", 2, (1, 5), "according to Beta"),
        (None, "beta", "first_credit", 1, (6,), "first reported by Beta"),
        ("d-b", None, "link", 3, (2, 4), "https://beta.test/b"),
    ]
    # B (2025-03-05) is dated after A (2025-03-02); a Source has no date.
    assert [c.later for c in batch.citations] == [False, False, True]


def test_link_to_secondary_domain_resolves_with_owning_profile():
    """A link to another domain form of a profile whose first domain is www.example.test resolves to the kept
    Document by URL (Requirements 9.1, 17.7)."""
    owned = dataclasses.replace(profile("gamma"), domains=("www.example.test", "example.test", "m.example.test"))
    profiles = {**PROFILES, "gamma": owned}
    context = dataclasses.replace(ctx(), profiles=profiles, matcher=SourceNameMatcher(profiles, CITED, ()),
                                  corpus_by_url={**CORPUS, "https://www.example.test/story": "d-g"})
    for href in ("https://example.test/story", "https://m.example.test/story/"):
        batch = find_all_citations([A], StubAdapter({"d-a": [link(href)]}), context)
        assert [(c.to_document, c.resolution) for c in batch.citations] == [("d-g", "url")], href


@pytest.mark.parametrize("raw, expected", [
    (link("https://beta.test/b", external_id="doi:10.9/unknown"), ("d-b", "url")),
    (link("https://beta.test/elsewhere", kind="reference", external_id="doi:10.1/b"), ("d-b", "external_id")),
])
def test_resolution_names_what_matched(raw, expected):
    """A target matched by URL has resolution url even when the citation has an external id; external_id only
    when the external id matched (Requirement 17.7)."""
    batch = find_all_citations([A], StubAdapter({"d-a": [raw]}), ctx())
    assert [(c.to_document, c.resolution) for c in batch.citations] == [expected]


def test_credit_of_unknown_source_is_dropped_or_given_a_row():
    """A credit to a key neither the matcher nor the store knows is dropped; a credit the matcher knows brings a
    Source row outside the corpus, of kind ``named`` when the entry has no kind (Requirements 17.1, 17.9)."""
    cited = (*CITED, CitedSourceName("council", "City Council", (), (), None))
    context = dataclasses.replace(ctx(), cited_sources=cited, matcher=SourceNameMatcher(PROFILES, cited, ()))
    raws = [credit("ghost", 1), credit("stored", 2), credit("council", 3)]
    batch = find_all_citations([A], StubAdapter({"d-a": raws}), context, known_sources={"stored"})
    assert [c.to_source for c in batch.citations] == ["council", "stored"]
    assert [(r["key"], r["kind"], r["in_corpus"]) for r in batch.new_sources] == [("council", "named", False)]


def test_fake_adapter_links_resolve():
    """The fake adapter's raw link citations go through the same resolution (Requirements 4.3, 4.8)."""
    from tests.fakes.adapter import FakeAdapter, FakeDocument  # noqa: PLC0415

    def fake(id_, source, links):
        return FakeDocument(id=id_, source=source, profile=source, url=f"https://{source}.test/{id_}",
                            canonical_url=f"https://{source}.test/{id_}", external_ids=(), headline="h",
                            headline_rebuilt=False, summary="", authors=(), venue=None, published_at=None,
                            date="2025-03-02", date_estimated=False, type="note", found_by="listing",
                            access="direct", text="t", sentences=("h",), links=links, references=(),
                            text_status="full")

    doc = fake("d-a", "alpha", ("https://beta.test/b", "https://other.test/x"))
    batch = find_all_citations([doc], FakeAdapter(), ctx())
    assert [(c.to_document, c.to_source, c.resolution) for c in batch.citations] == [
        (None, "site_other_test", "host"), ("d-b", None, "url")]


# ---------------------------------------------------------------------------
# The cite subcommand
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


def body(tag: str) -> str:
    return "The Harbour Board met. " + " ".join(f"{tag}{i} word{tag}{i}" for i in range(60))


ALPHA1, BETA1 = "https://alpha.test/n/1", "https://beta.test/n/1"
RECORDS = [
    FakeRecord("alpha", ALPHA1, "Harbour Board vote", "2025-03-02", body("a"),
               cites=(BETA1, PRIMARY, "https://other.test/page")),
    FakeRecord("beta", BETA1, "Harbour Board reply", "2025-03-05", body("b"), cites=(ALPHA1,)),
]


def graph(run_dir):
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        return (store.read("graph_nodes"), store.read("graph_relationships"),
                {i: store.read("cites_from", {"id": i, "limit": 50}) for i in (doc_id(ALPHA1), doc_id(BETA1))})
    finally:
        store.close()


def test_cite_subcommand_end_to_end_and_rerun(tmp_path, monkeypatch, capsys, fake_adapter):
    """`tracehound --json cite` after collect writes CITES edges, primary documents and site sources; running it
    again leaves the graph and citations.jsonl unchanged (Property 39; Requirements 4.3, 4.8, 13.3, 17.1)."""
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
    run_dir = runs / "demo"
    config = load_run_config(run_dir / "run.toml")
    write_run_config(dataclasses.replace(config, primary=PrimarySettings(domains=("gov.test",))),
                     run_dir / "run.toml")
    code, envelope = cli("collect", "demo", "--offline")
    assert code == ExitCode.OK, envelope["errors"]

    code, envelope = cli("cite", "demo")
    assert code == ExitCode.OK, envelope["errors"]
    result = envelope["result"]
    assert result["documents"] == 2 and result["citations"] == 4
    assert result["by_kind"] == {"link": 4} and result["by_resolution"] == {"host": 1, "url": 3}
    assert result["new_sources"] == ["site_gov_test", "site_other_test"]
    assert result["primary_documents"] == [doc_id(PRIMARY)]

    nodes, rels, cites = graph(run_dir)
    assert sorted((r["to_label"], r["to_id"], r["resolution"], r["later"]) for r in cites[doc_id(ALPHA1)]) == sorted([
        ("Document", doc_id(PRIMARY), "url", False), ("Document", doc_id(BETA1), "url", True),
        ("Source", "site_other_test", "host", False)])
    assert [(r["to_id"], r["later"]) for r in cites[doc_id(BETA1)]] == [(doc_id(ALPHA1), False)]
    primary = next(dict(n["properties"]) for n in nodes if n["key"] == doc_id(PRIMARY))
    assert (primary["status"], primary["type"], primary["counted"], primary["found_by"]) == (
        "reference", "primary", False, "citation")
    published = {(r["from_key"], r["to_key"]) for r in rels if r["type"] == "PUBLISHED"}
    assert ("site_gov_test", doc_id(PRIMARY)) in published
    assert read_manifest(run_dir)["generations"]["1"]["stages"]["cite"]["status"] == "ok"
    lines = (run_dir / "analyse" / "citations.jsonl").read_bytes()

    code, envelope = cli("cite", "demo")
    assert code == ExitCode.OK and envelope["result"]["citations"] == 4
    assert envelope["result"]["new_sources"] == [] and envelope["result"]["primary_documents"] == []
    assert graph(run_dir) == (nodes, rels, cites)
    assert (run_dir / "analyse" / "citations.jsonl").read_bytes() == lines

    # A document that is no longer ok loses its outgoing CITES edges on the next cite.
    store = open_store(graph_path(run_dir))
    try:
        store.write("upsert_documents", [{"id": doc_id(ALPHA1), "status": "unreadable", "counted": True,
                                          "type": "note", "text_status": None, "reason": "http_404"}])
    finally:
        store.close()
    code, envelope = cli("cite", "demo")
    assert code == ExitCode.OK and envelope["result"]["citations"] == 1
    _, _, after = graph(run_dir)
    assert after[doc_id(ALPHA1)] == [] and after[doc_id(BETA1)] == cites[doc_id(BETA1)]
