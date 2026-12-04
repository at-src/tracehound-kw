"""Export to report.json and graph.json (Requirements 6.8, 11.7, 13.6, 13.7, 26.x, 27.1-27.4, 27.8-27.11,
41.4, 42.3, 42.5, 48.10, 49.15, 49.16; Properties 33, 49, 50, 57)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from tests.fakes.adapter import FakeAdapter
from tests.unit.report.graphs import ALL, FAKE, NOUNS, SETTINGS, build, completeness
from tracehound.errors import UsageError
from tracehound.graph.interface import open_store
from tracehound.report import export

DOCS = {
    "a1": {"source": "a", "date": "2025-03-01", "tone": -1, "summary": "one two three four five six"},
    "a2": {"source": "a", "date": "2025-03-02", "tone": 1, "text_status": "partial"},
    "b1": {"source": "b", "date": "2025-03-02", "tone": 0, "text_status": None},
    "c1": {"source": "c", "date": "2025-03-03", "tone": 1},
}
CARRIES = [("a1", "k1", "asserted"), ("a2", "k1", "hedged"), ("b1", "k1", "hedged"), ("c1", "k1", "asserted")]
CITES = [("a2", "a1"), ("b1", "a1"), ("c1", "b1")]


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "g.rl")
    yield s
    s.close()


def full_graph(store, **kw):
    args = {"sources": {"a": "uk", "b": "us", "c": None}, "docs": DOCS, "carries": CARRIES, "cites": CITES,
            "event": "2025-03-02", "statements": [{"key": "st", "label": "Board statement", "date": "2025-03-02"}],
            "mentions": [("b1", "st", "phrase")]}
    args.update(kw)
    build(store, **args)


def report_of(store, **kw):
    report, _ = export.build_report(store, settings=kw.pop("settings", SETTINGS), nouns=NOUNS, rules=[],
                                    text=export.fnd.load_text(), **kw)
    return report


def test_sections_follow_analyses_and_conditions(store):
    """Sections appear in REPORT_SECTIONS order only when their analyses ran and their conditions hold; the fake
    adapter's skipped tone and language leave out the coverage section and are listed with reasons (Requirement
    6.8, 27.2; Property 33)."""
    full_graph(store)
    order = report_of(store)["section_order"]
    assert order == [s.key for s in export.REPORT_SECTIONS]

    store.run("upsert_run", {"id": "demo-g0001", "props": {"analyses_ran": list(FAKE), "event_date": None}})
    report = report_of(store, adapter=FakeAdapter())
    assert set(report["section_order"]) == {"covers", "citation_graph", "first_reporter", "origin", "reach",
                                            "ranking", "timeline", "sources", "documents", "limits"}
    assert "tone" in report["limits"]["skipped_analyses"]["analyses"]
    assert report["limits"]["rater_agreement"]["status"] == "did not apply"
    assert all("median_tone" not in row for row in report["sections"]["sources"]["rows"])
    # The export stage counts event only with an event date and region only with two regions.
    assert export.effective_analyses(store, {"analyses_ran": ["claims"]}, ["timeline", "event", "region"]) == [
        "claims", "timeline", "region"]


def test_run_block_and_title_quote_the_topic(store):
    """The run block holds the topic exactly as written, nouns, window and the graph hash; titles quote the
    topic (Requirement 27.1)."""
    full_graph(store, topic="the so-called campaign")
    report = report_of(store, graph_sha256="abc")
    run = report["run"]
    assert (run["topic"], run["topic_quoted"]) == ("the so-called campaign", '"the so-called campaign"')
    assert run["nouns"] == {"document": ["story", "stories"], "source": ["outlet", "outlets"]}
    assert run["graph_sha256"] == "abc" and run["window"]["start"] == "2025-03-01"
    assert run["statements"] == [{"key": "st", "label": "Board statement", "date": "2025-03-02"}]
    assert report["sections"]["covers"]["title"] == 'What the run covers for "the so-called campaign"'
    assert {n["id"] for n in report["graph_view"]["nodes"]} == {"a", "b", "c"}


def test_summaries_are_trimmed_and_readable_documents_get_reader_paths(store):
    """Each document row's summary is cut to report.summary_words; reader paths only for full or partial text,
    and every headline is kept whole (Requirement 27.4)."""
    full_graph(store)
    rows = {r["id"]: r for r in report_of(store, settings=replace(SETTINGS, summary_words=3))
            ["sections"]["documents"]["rows"]}
    assert rows["a1"]["summary"] == "one two three\u2026"
    assert (rows["a1"]["reader"], rows["a2"]["reader"], rows["b1"]["reader"]) == (
        "articles/a1.html", "articles/a2.html", None)
    assert rows["a1"]["headline"] == "Headline a1" and (rows["a1"]["direct"], rows["a1"]["total"]) == (2, 3)


def test_no_text_or_sentences_leave_the_graph(store, tmp_path):
    """report.json and graph.json hold no Text or Sentence node and no full text or subject sentence
    (Requirements 27.8, 49.15, 49.16; Property 57)."""
    full_graph(store, texts={"a1": "FULLTEXTMARKER body of the story"}, sentences={"a1": "SENTENCEMARKER here"})
    export.export_run(store, tmp_path / "out", settings=SETTINGS, nouns=NOUNS)
    for name in ("report.json", "graph.json"):
        raw = (tmp_path / "out" / name).read_text(encoding="utf-8")
        assert "FULLTEXTMARKER" not in raw and "SENTENCEMARKER" not in raw, name
    graph = json.loads((tmp_path / "out" / "graph.json").read_text(encoding="utf-8"))
    assert {n["label"] for n in graph["nodes"]} <= {"Source", "Document", "Claim", "Run", "Statement"}
    assert not any(r["type"] in ("HAS_TEXT", "HAS_SENTENCE") for r in graph["relationships"])


def test_regions_section_marks_small_bases(store):
    """With two regions the regions section shows each region, its tone and framing, and marks bases below
    report.min_n in the same sentence (Requirements 42.3, 42.5; Property 49)."""
    full_graph(store)
    regions = report_of(store, settings=replace(SETTINGS, min_n=2))["sections"]["regions"]
    rows = {r["region"]: r for r in regions["rows"]}
    assert set(rows) == {"uk", "us", "unknown"}
    assert rows["uk"]["small_bases"] == [] and "documents" in rows["us"]["small_bases"]
    assert "Us: " not in " ".join(regions["notes"])
    assert "us: 1 story from 1 outlet; the base is below 2." in regions["notes"]
    assert "uk: 2 stories from 1 outlet." in regions["notes"]
    store.run("upsert_run", {"id": "demo-g0001", "props": {"analyses_ran": [a for a in ALL if a != "region"]}})
    assert "regions" not in report_of(store)["section_order"]


def test_later_statements_quote_the_label_and_mark_small_bases(store):
    """Later-statement rows are worded with the claim and statement labels in quotes, with their base, and
    marked when the base is below report.min_n (Requirement 41.4; Property 50)."""
    full_graph(store)
    later = report_of(store, settings=replace(SETTINGS, min_n=5))["sections"]["later_statements"]
    assert later["notes"] == ['1 of 3 stories (33%) carrying "claim k1" and dated on or after 2025-03-02 '
                              'mentioned "Board statement"; the base is below 5.']
    assert later["parts"]["statement_mentions"]["rows"][0]["mentioning"] == 1


def test_limits_list_every_entry(store):
    """Every limit entry is present with a status, including the ones not measured or that did not apply
    (Requirements 13.6, 13.7, 27.3, 48.10)."""
    full_graph(store)
    completeness(store, "a", listed=4, attempted=4, extracted=3, unreadable_total=1, read_full=2, read_partial=1)
    limits = report_of(store)["limits"]
    assert set(limits) == {"completeness", "partial_text", "estimated_dates", "failed_batches", "rater_agreement",
                           "language_rules", "credit_resolution", "pagerank", "link_list", "archived",
                           "skipped_analyses", "model_usage", "budget_notes", "outlet_scope"}
    assert all("status" in v for k, v in limits.items() if k != "failed_batches")
    assert (limits["partial_text"]["count"], limits["partial_text"]["base"]) == (1, 4)
    assert limits["archived"]["status"] == "did not apply" and limits["link_list"]["status"] == "did not apply"
    assert limits["language_rules"]["status"] == "not measured"
    assert limits["completeness"]["totals"]["found"] == 4


def test_excerpts_write_trimmed_copies_and_leave_normal_files_alone(store, tmp_path):
    """--excerpts N writes trimmed copies without reader paths; the normal files are byte-identical to an
    export without it; an invalid N is refused with USAGE and nothing is written (Requirements 27.10, 27.11)."""
    full_graph(store)
    plain = export.export_run(store, tmp_path / "plain", settings=SETTINGS, nouns=NOUNS)
    both = export.export_run(store, tmp_path / "both", settings=SETTINGS, nouns=NOUNS, excerpts=2)
    assert plain.files == ("report.json", "graph.json")
    for name in plain.files:
        assert (tmp_path / "plain" / name).read_bytes() == (tmp_path / "both" / name).read_bytes()
    report = json.loads((tmp_path / "both" / "report.excerpts.json").read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in report["sections"]["documents"]["rows"]}
    assert rows["a1"]["summary"] == "one two\u2026" and all(r["reader"] is None for r in rows.values())
    graph = json.loads((tmp_path / "both" / "graph.excerpts.json").read_text(encoding="utf-8"))
    doc = next(n for n in graph["nodes"] if n["key"] == "a1")
    assert doc["properties"]["summary"] == "one two\u2026"
    assert both.files[2:] == ("report.excerpts.json", "graph.excerpts.json")
    for bad in (0, -1, True):
        with pytest.raises(UsageError):
            export.export_run(store, tmp_path / "bad", settings=SETTINGS, nouns=NOUNS, excerpts=bad)
    assert not (tmp_path / "bad").exists()


def test_read_report_refuses_other_files(tmp_path):
    """read_report accepts only schema version 3 reports (Requirement 27.1)."""
    path = tmp_path / "r.json"
    path.write_text('{"schema_version": 2}', encoding="utf-8")
    with pytest.raises(UsageError):
        export.read_report(path)


# --- The export subcommand ---------------------------------------------------------

PROFILE = 'key = "{key}"\nname = "{key}"\nadapter = "fake"\nkind = "desk"\ndomains = ["{key}.test"]\n\n' \
          '[access]\nstatus = "open"\n'
BASE = '[model]\nprovider = "fake"\n\n[report]\nfindings_rules = "rules.toml"\n'


def _records():
    from tests.fakes.adapter import FakeRecord  # noqa: PLC0415

    words = " ".join(f"w{i}" for i in range(150))
    return [FakeRecord("alpha", "https://alpha.test/n/1", "Harbour Board approves the pier", "2025-03-02",
                       f"The Harbour Board approved the pier. {words}.", summary="The board approved the pier."),
            FakeRecord("beta", "https://beta.test/n/1", "Harbour Board pier approved", "2025-03-03",
                       f"The Harbour Board approved the pier, alpha said. {words}.",
                       cites=("https://alpha.test/n/1",))]


def test_export_command(tmp_path, monkeypatch, capsys, fake_adapter):
    """`tracehound export` runs after rank, writes report.json and graph.json to <run>/report, refuses an
    invalid run-local rules file and an invalid --excerpts with USAGE and nothing written (Requirements 27.1,
    27.6, 27.10)."""
    from tracehound.cli import main  # noqa: PLC0415
    from tracehound.errors import ExitCode  # noqa: PLC0415

    sources = tmp_path / "sources"
    sources.mkdir()
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE.format(key=key), encoding="utf-8")
    (tmp_path / "base.toml").write_text(BASE, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    fake_adapter.load(_records())
    runs = tmp_path / "runs"

    def cli(*argv: str) -> tuple[int, dict]:
        code = main(["--json", "--runs-dir", str(runs), *argv])
        return code, json.loads(capsys.readouterr().out)

    assert cli("init", "demo", "--from-config", str(tmp_path / "base.toml"), "--adapter", "fake", "--topic", "t",
               "--subject", "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31",
               "--sources", "alpha,beta")[0] == ExitCode.OK
    for stage in ("collect", "cite", "claims", "rank"):
        argv = (stage, "demo", "--offline") if stage == "collect" else (stage, "demo")
        code, envelope = cli(*argv)
        assert code == ExitCode.OK, envelope
    run_dir = runs / "demo"
    (run_dir / "rules.toml").write_text("[[rules]\n", encoding="utf-8")
    code, envelope = cli("export", "demo")
    assert code == ExitCode.USAGE and "rules.toml" in envelope["errors"][0]["message"]
    assert not (run_dir / "report").exists()
    (run_dir / "rules.toml").unlink()
    (run_dir / "rules.toml").write_bytes(export.fnd.resources.files("tracehound.report")
                                         .joinpath("findings.toml").read_bytes())
    code, envelope = cli("export", "demo", "--excerpts", "0")
    assert code == ExitCode.USAGE and not (run_dir / "report").exists()
    code, envelope = cli("export", "demo")
    assert code == ExitCode.OK, envelope
    report = export.read_report(run_dir / "report" / "report.json")
    assert "coverage" not in report["section_order"] and "documents" in report["section_order"]
    assert report["run"]["graph_sha256"] == export.file_sha256(run_dir / "demo.rl")
    assert {"timeline", "findings"} <= set(report["run"]["analyses_ran"])
    assert Path(run_dir / "report" / "graph.json").is_file()
    # Export opens the graph read-only and records the stage in manifest.json only: the .rl file is unchanged,
    # and a second export of the same graph writes the same bytes, graph_sha256 included.
    first = {name: (run_dir / "report" / name).read_bytes() for name in ("report.json", "graph.json")}
    graph_before = (run_dir / "demo.rl").read_bytes()
    code, envelope = cli("export", "demo")
    assert code == ExitCode.OK, envelope
    assert (run_dir / "demo.rl").read_bytes() == graph_before
    assert {name: (run_dir / "report" / name).read_bytes() for name in first} == first
    assert envelope["result"]["graph_sha256"] == export.file_sha256(run_dir / "demo.rl")
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    record = manifest["generations"]["1"]["stages"]["export"]
    assert record["status"] == "ok" and {"timeline", "findings"} <= set(record["analyses"])


def test_findings_name_sources_by_name(store):
    """Finding text names a source by its name, never its key; the reach rows carry source_name for this
    (Requirements 27.5, 27.6)."""
    full_graph(store)
    text = export.fnd.load_text()
    report, _ = export.build_report(store, settings=SETTINGS, nouns=NOUNS, rules=export.fnd.load_rules(None, text),
                                    text=text)
    reach_rows = report["sections"]["reach"]["rows"]
    assert reach_rows and all(r["source_name"] == r["source"].upper() for r in reach_rows if r["source"])
    reach = [f for f in report["findings"] if f["key"] == "largest_reach"]
    assert reach, [f["key"] for f in report["findings"]]
    top = max(reach_rows, key=lambda r: (r["total"], r["direct"]))
    assert f'from {top["source_name"]} is reached' in reach[0]["details"][0]
    assert f'from {top["source"]} is reached' not in reach[0]["details"][0]


def test_related_documents_reach_report_and_site_data(store):
    """report.json holds the related documents of each counted document, and the site data gives each story its
    rs and rc lists in story ids (Requirements 8.1, 8.2, 8.3)."""
    from tracehound.report.site_data import site_payload  # noqa: PLC0415

    full_graph(store, cites=[*CITES, ("c1", "a1")])
    report = report_of(store)
    related = report["related"]
    assert related["queries"] == ["shared_references", "co_cited"] and related["params"] == {"limit": 5}
    assert related["documents"]["a2"]["shared_references"] == [
        {"id": "b1", "shared": 1, "items": ["a1"]}, {"id": "c1", "shared": 1, "items": ["a1"]}]
    assert related["documents"]["a1"] == {"shared_references": [],
                                          "co_cited": [{"id": "b1", "together": 1, "citing": ["c1"]}]}
    stories = {s["id"]: s for s in site_payload(report, export.build_graph(store, "demo-g0001"))["graph"]["stories"]}
    assert stories[0]["rc"] == [[2, 1, ["c1"]]] and "rs" not in stories[0]
    assert stories[1]["rs"] == [[2, 1, [0]], [3, 1, [0]]]


# --- Citation purpose ---------------------------------------------------------------

REFERENCE = ("UNWIND $rows AS r MATCH (:Document {id: r.f})-[c:CITES]->(:Document {id: r.t}) "
             "SET c.kind = 'reference'")


def purpose_graph(store, purposes):
    """The full graph with every citation a reference, and ``purposes`` {(from, to): purpose} set on some."""
    full_graph(store)
    store._committed(REFERENCE, {"rows": [{"f": f, "t": t} for f, t in CITES]}, "test")  # noqa: SLF001
    if purposes:
        store.write("set_cites_purpose", [{"from_id": f, "to_id": t, "purpose": p, "influential": False,
                                           "contexts": ["They used the method of a1."]}
                                          for (f, t), p in sorted(purposes.items())])


def test_purpose_counts_and_reliance_export(store):
    """purpose_counts counts reference citations by purpose; the export adds citation_purpose to the limits and
    a reliance block, and the site data passes them on with the purpose words of each edge (Requirements 10.4,
    10.5, 10.6)."""
    from tracehound.report.site_data import site_payload  # noqa: PLC0415

    purpose_graph(store, {("a2", "a1"): ["methodology"], ("b1", "a1"): []})
    assert store.read("purpose_counts") == [{"with_purpose": 1, "unknown": 2, "reliance": 1, "base": 3,
                                             "labelled": 2}]
    report = report_of(store)
    assert report["limits"]["citation_purpose"] == {"status": "measured", "query": "purpose_counts", "params": {},
                                                    "with_purpose": 1, "unknown": 2, "reliance": 1, "base": 3}
    docs = report["reliance"]["documents"]
    assert report["reliance"]["queries"]["reliance_reach"] == "reliance_reach"
    assert docs["a1"] == {"direct": 2, "total": 3, "others": 3, "upstream": 0, "reliance_direct": 1,
                          "reliance_total": 1, "reliance_upstream": 0}
    assert docs["c1"]["upstream"] == 2 and docs["c1"]["reliance_upstream"] == 0
    payload = site_payload(report, export.build_graph(store, "demo-g0001"))["graph"]
    assert payload["purpose"] == {"with_purpose": 1, "unknown": 2, "reliance": 1, "base": 3}
    stories = {s["id"]: s for s in payload["stories"]}
    assert stories[0]["rl"] == [2, 3, 3, 0, 1, 1, 0]
    edge = next(e for e in payload["edges"] if e["f"] == 1)
    assert edge["pu"] == ["methodology"] and edge["cx"] == "They used the method of a1."


def test_no_purpose_data_adds_nothing(store, tmp_path):
    """Without any reference citation looked up for a purpose, the export has no citation_purpose and no
    reliance block, and the site data no purpose fields (Requirement 10.5)."""
    from tracehound.report.site_data import site_payload  # noqa: PLC0415

    purpose_graph(store, {})
    assert store.read("purpose_counts")[0]["labelled"] == 0
    export.export_run(store, tmp_path / "out", settings=SETTINGS, nouns=NOUNS)
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert "citation_purpose" not in report["limits"] and "reliance" not in report
    payload = site_payload(report, export.build_graph(store, "demo-g0001"))["graph"]
    assert "purpose" not in payload and not any("rl" in s for s in payload["stories"])
    assert not any("pu" in e or "cx" in e for e in payload["edges"])
