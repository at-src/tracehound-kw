"""The static report site, reader pages and the `report` subcommand (Requirements 11.5, 22.7, 22.9, 23.7, 24.6,
25.6, 26.9, 28.1-28.11, 29.1-29.8, 39.2, 39.5, 41.4, 42.3, 42.6, 43.7, 45.5, 49.12-49.14; Properties 25, 26)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.unit.report.test_export import BASE, PROFILE, _records, full_graph, report_of
from tracehound.graph.interface import open_store
from tracehound.report import build
from tracehound.report import findings as fnd

SITE = build.site_template()
SHARE = re.compile(r"\d[\d,]* of \d[\d,]* [^()]*?\(\d+%\)")
HOSTILE = '</script><script>alert(1)</script> & <img src=x onerror="alert(2)"> \u2028\u2029'


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "g.rl")
    yield s
    s.close()


@pytest.fixture
def report(store):
    full_graph(store, texts={"a1": "First paragraph.\n\nSecond <b>bold</b> paragraph.", "a2": "Line one\nLine two"})
    return json.loads(json.dumps(report_of(store)))


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def test_sections_follow_report_order_and_presence(report):
    """Sections appear in the fixed order, only when report.json holds them, numbered 1, 2, 3 ... with no gaps
    (Requirements 28.1, 28.2)."""
    view = build.build_view(report)
    keys = [s["key"] for s in view["sections"]]
    assert keys == [k for k in build.SECTION_ORDER if k in report["sections"]]
    assert [s["number"] for s in view["sections"]] == list(range(1, 15))
    assert view["sections"][4]["title"] == "How many other stories reach each story along citations"
    assert view["sections"][5]["title"] == "Which outlets the citation graph ranks highest"
    assert view["sections"][10]["title"] == "Stories per day"
    assert view["sections"][11]["title"] == "Outlet by outlet"

    del report["sections"]["coverage"], report["sections"]["event_split"]
    view = build.build_view(report)
    assert [s["key"] for s in view["sections"]] == [k for k in build.SECTION_ORDER if k in report["sections"]]
    assert [s["number"] for s in view["sections"]] == list(range(1, 13))


def test_sentences_filled_neutral_with_bases(report):
    """Every sentence is filled (no placeholder left), holds no excluded word, and every percentage comes with its
    count and base (Requirements 28.3, 39.2, 39.5, 41.4, 42.3; Property 26 as an ordinary test)."""
    text = fnd.load_text()
    for value in _strings(text):
        assert fnd.banned_word(value) is None, value
        assert "!" not in value
    view = build.build_view(report, text, min_n=2)
    sentences = build.view_sentences(view)
    assert any("4 of 4 stories (100%)" in s for s in sentences)
    assert any("the base is below 2" in s for s in sentences)
    for sentence in sentences:
        assert "{" not in sentence and "}" not in sentence, sentence
        assert fnd.banned_word(sentence) is None, sentence
        for match in re.finditer(r"\d+%", sentence):
            assert any(m.start() <= match.start() < m.end() for m in SHARE.finditer(sentence)), sentence
    labels = view["labels"]
    assert labels["showing"] == "Showing {shown} of {total} stories"
    assert view["title"] == 'Report on "the pier vote"'


def test_data_js_escapes_hostile_strings(report):
    """data.js holds no raw <, >, &, U+2028 or U+2029, and reads back to the same values (Requirement 28.9;
    Property 25 as an ordinary test)."""
    report["sections"]["documents"]["rows"][0]["headline"] = HOSTILE
    report["run"]["topic"] = HOSTILE
    view = build.build_view(report)
    script = build.data_js(report, view)
    for char in "<>&\u2028\u2029":
        assert char not in script
    lines = script.split("\n")
    assert lines[0].startswith("window.TRACEHOUND_DATA = ") and lines[0].endswith(";")
    data = json.loads(lines[0][len("window.TRACEHOUND_DATA = "):-1])
    assert data == report
    assert json.loads(lines[1][len("window.TRACEHOUND_VIEW = "):-1]) == view


def test_reader_pages(report, tmp_path):
    """Reader pages exist only for documents read in full or in part, escape every value, hold no script, event
    handler or remote resource, and are rebuilt byte for byte; stale pages are removed (Requirements 28.10,
    49.12-49.14)."""
    rows = {r["id"]: r for r in report["sections"]["documents"]["rows"]}
    rows["a1"]["headline"] = HOSTILE
    rows["c1"]["url"] = "javascript:alert(1)"
    out = tmp_path / "site"
    (out / "articles").mkdir(parents=True)
    (out / "articles" / "old.html").write_text("x", encoding="utf-8")
    texts = {"a1": "One.\n\n" + HOSTILE + "\r\nThree.", "a2": "Line one\nLine two", "b1": "never shown"}
    built = build.build_site(report, texts, out)
    assert built.readers == ("articles/a1.html", "articles/a2.html", "articles/c1.html")
    assert sorted(p.name for p in (out / "articles").iterdir()) == ["a1.html", "a2.html", "c1.html", "present.js"]
    first = (out / "articles" / "a1.html").read_bytes()
    for name in ("a1", "a2", "c1"):
        page = (out / "articles" / f"{name}.html").read_text(encoding="utf-8")
        assert "<script" not in page.lower()
        assert not re.search(r"<[^>]*\son\w+\s*=[^>]*>", page)
        assert set(re.findall(r'(?:href|src)="([^"]*)"', page)) <= {"../style.css", "../index.html",
                                                                    f"https://{name[0]}.test/{name}"}
    page = first.decode("utf-8")
    assert f"<p>{html_escaped(HOSTILE).strip()}</p>" in page and "<p>One.</p>" in page and "<p>Three.</p>" in page
    assert 'rel="noopener noreferrer"' in page
    assert "Only part of the text" in (out / "articles" / "a2.html").read_text(encoding="utf-8")
    assert "javascript" not in (out / "articles" / "c1.html").read_text(encoding="utf-8")
    assert "No saved text" in (out / "articles" / "c1.html").read_text(encoding="utf-8")
    assert {"index.html", "app.js", "style.css", "documents.js", "data.js"} <= set(built.files)
    assert "text.json" not in built.files
    data_bytes = (out / "data.js").read_bytes()
    build.build_site(report, texts, out)
    assert (out / "articles" / "a1.html").read_bytes() == first and (out / "data.js").read_bytes() == data_bytes


def html_escaped(value: str) -> str:
    import html  # noqa: PLC0415

    return html.escape(value, quote=True)


def test_reader_texts_query(store):
    """texts_for_reader returns the text of documents read in full or in part only, ordered by id (Requirement
    28.10)."""
    full_graph(store, texts={"a1": "A", "a2": "B", "b1": "C"})
    assert build.reader_texts(store) == {"a1": "A", "a2": "B"}


@pytest.mark.parametrize("name", ["app.js", "documents.js", "index.html", "summary.html", "site.js", "explore.js",
                                  "language.js", "search.js"])
def test_site_scripts_insert_text_only_and_stay_offline(name):
    """The page scripts never write HTML strings, evaluate code or reach the network (Requirements 28.11, 49.12)."""
    # The SVG namespace is a name, not an address that is requested.
    source = (SITE / name).read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
    for pattern in (r"innerHTML", r"outerHTML", r"insertAdjacentHTML", r"document\.write", r"\beval\(",
                    r"new Function", r"\bfetch\(", r"XMLHttpRequest", r"WebSocket", r"https?://", r"//[a-z0-9.-]+\.\w"):
        assert not re.search(pattern, source), (name, pattern)


def test_document_filters():
    """The document filters offer every value in the rows, unknown for a missing region, type or status, direct
    for a missing access route, the date range, the event side and the tone range only when they apply, and pages
    of 200 (Requirements 29.1-29.8)."""
    rows = [{"id": "d1", "source": "b", "source_name": "Beta", "region": "uk", "type": "article", "status": "ok",
             "access": None, "date": "2025-03-04", "tone": 1.0},
            {"id": "d2", "source": "a", "source_name": "Alpha", "region": None, "type": None, "status": "unreadable",
             "access": "archived", "date": None, "tone": None},
            {"id": "d3", "source": "a", "source_name": "Alpha", "region": "us", "type": "article", "status": "ok",
             "access": "direct", "date": "2025-03-01", "tone": None}]
    f = build.document_filters(rows, {"event_date": "2025-03-02", "analyses_ran": ["tone"]})
    assert f["sources"] == [{"value": "a", "label": "Alpha"}, {"value": "b", "label": "Beta"}]
    assert f["regions"] == ["uk", "unknown", "us"] and f["types"] == ["article", "unknown"]
    assert f["statuses"] == ["ok", "unreadable"] and f["access"] == ["archived", "direct"]
    assert (f["date_min"], f["date_max"], f["event_date"]) == ("2025-03-01", "2025-03-04", "2025-03-02")
    assert f["tone"] is True and (f["tone_min"], f["tone_max"], f["page_size"]) == (-2, 2, 200)
    f = build.document_filters([dict(r, tone=None) for r in rows], {"analyses_ran": []})
    assert f["tone"] is False and f["event_date"] is None


def test_non_finite_numbers_become_null(report, tmp_path):
    """NaN and infinite numbers in report data are written as null and shown as not measured, instead of failing
    the build (Requirement 28.9)."""
    report["sections"]["documents"]["rows"][0]["tone"] = float("nan")
    report["limits"]["completeness"]["totals"]["found"] = float("inf")
    build.build_site(report, {}, tmp_path / "site")
    script = (tmp_path / "site" / "data.js").read_text(encoding="utf-8")
    data = json.loads(script.split("\n")[0][len("window.TRACEHOUND_DATA = "):-1])
    assert data["sections"]["documents"]["rows"][0]["tone"] is None
    assert data["limits"]["completeness"]["totals"]["found"] is None
    assert "NaN" not in script and "Infinity" not in script


def test_report_command(tmp_path, monkeypatch, capsys, fake_adapter):
    """`tracehound report` needs export, then writes the site with reader pages to <run>/report, or to --out with
    report.json and graph.json beside it (Requirements 28.1, 28.9)."""
    from tracehound.cli import main  # noqa: PLC0415
    from tracehound.errors import ExitCode  # noqa: PLC0415

    sources = tmp_path / "sources"
    sources.mkdir()
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE.format(key=key), encoding="utf-8")
    (tmp_path / "base.toml").write_text(BASE.replace('findings_rules = "rules.toml"\n', ""), encoding="utf-8")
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
        assert cli(*argv)[0] == ExitCode.OK
    code, envelope = cli("report", "demo")
    assert code == ExitCode.USAGE and "export" in envelope["errors"][0]["message"]
    assert cli("export", "demo")[0] == ExitCode.OK
    code, envelope = cli("report", "demo")
    assert code == ExitCode.OK, envelope
    folder = runs / "demo" / "report"
    assert {"index.html", "data.js", "app.js", "documents.js", "style.css", "report.json", "graph.json",
            "explorer.html", "explorer.js", "worker.js", "explorer-queries.json"} <= {p.name for p in folder.iterdir()}
    assert (folder / "vendor" / "relate" / "relate_bg.wasm").is_file()
    assert 'href="explorer.html"' in (folder / "index.html").read_text(encoding="utf-8")
    assert json.loads((folder / "explorer-queries.json").read_text(encoding="utf-8"))["saved"]
    # report opens the graph read-only: graph_sha256 still names the .rl file as it is.
    sha = json.loads((folder / "report.json").read_text(encoding="utf-8"))["run"]["graph_sha256"]
    from tracehound.report.export import file_sha256  # noqa: PLC0415
    assert sha == file_sha256(runs / "demo" / "demo.rl")
    readable = [r for r in json.loads((folder / "report.json").read_text(encoding="utf-8"))["sections"]["documents"]
                ["rows"] if r.get("reader")]
    assert envelope["result"]["readers"] == len(readable) == len(list((folder / "articles").glob("*.html")))
    other = tmp_path / "elsewhere"
    code, envelope = cli("report", "demo", "--out", str(other))
    assert code == ExitCode.OK and (other / "index.html").is_file() and (other / "graph.json").is_file()
    assert isinstance(Path(envelope["result"]["index"]), Path)
    # A report.json exported from another state of the graph is refused: export has to run first.
    report_json = folder / "report.json"
    data = json.loads(report_json.read_text(encoding="utf-8"))
    data["run"]["graph_sha256"] = "0" * 64
    report_json.write_text(json.dumps(data), encoding="utf-8")
    manifest_before = (runs / "demo" / "manifest.json").read_bytes()
    code, envelope = cli("report", "demo")
    assert code == ExitCode.USAGE and "run export" in envelope["errors"][0]["message"]
    assert (runs / "demo" / "manifest.json").read_bytes() == manifest_before
