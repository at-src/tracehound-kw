"""The papers adapter on synthetic OpenAlex responses (Requirements 34.1-34.16, 14.5, design Property 33)."""

from __future__ import annotations

import datetime
import json
import shutil
import urllib.parse
from pathlib import Path

import pytest

from tests.fakes.transport import FakeClock
from tracehound.adapters.papers import PapersAdapter, rebuild_abstract
from tracehound.cli import main
from tracehound.collect import fetch
from tracehound.collect.fetch import Fetcher
from tracehound.collect.records import KnownDocuments
from tracehound.config import CollectSettings, RelevanceSettings, Subject, Window
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.profiles import load_profiles
from tracehound.runs import graph_path

PROFILE = Path(__file__).resolve().parents[3] / "sources" / "openalex.toml"


def work(n: int, year: int, refs: list[int], abstract: str | None, author: str) -> dict:
    index: dict[str, list[int]] = {}
    for i, word in enumerate((abstract or "").split()):
        index.setdefault(word, []).append(i)
    return {"id": f"https://openalex.org/W{n}", "doi": f"https://doi.org/10.1000/w{n}", "title": f"Paper {n}",
            "publication_date": f"{year}-06-01", "publication_year": year, "type": "article",
            "authorships": [{"author": {"id": f"https://openalex.org/A{n}", "display_name": author},
                             "institutions": []}],
            "referenced_works": [f"https://openalex.org/W{r}" for r in refs],
            "abstract_inverted_index": index or None, "primary_location": {"source": {"display_name": "Venue"}}}


# W1 is the seed. It cites W2 and W3; W4 and W5 cite W1. W2 has no abstract.
WORKS = {1: work(1, 2017, [2, 3], "Attention layers replace recurrence. Transformers train fast.", "Ann Lee"),
         2: work(2, 2014, [], None, "Bo Chan"),
         3: work(3, 2015, [2], "Alignment helps translation.", "Cy Dee"),
         4: work(4, 2018, [1], "We build on the Transformer.", "Di Eng"),
         5: work(5, 2019, [1, 4], "Pretraining a Transformer encoder.", "Ed Fox")}


class FakeOpenAlex:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url, *, headers, max_bytes, max_redirects, timeout):  # noqa: ANN001, ANN201, ARG002
        self.urls.append(url)
        parts = urllib.parse.urlsplit(url)
        query = dict(urllib.parse.parse_qsl(parts.query))
        if parts.path == "/robots.txt":
            return fetch.TransportResponse(404, {}, b"", url, False, 0)
        if parts.path.startswith("/works/"):
            body = WORKS[1]
        else:
            flt = query.get("filter", "")
            if flt.startswith("openalex_id:"):
                ids = [int(i[1:]) for i in flt.split(",")[0].removeprefix("openalex_id:").split("|")]
                rows = [WORKS[i] for i in ids if i in WORKS]
            elif flt.startswith("cites:W1"):
                rows = [WORKS[5], WORKS[4]]
            else:
                rows = []
            body = {"meta": {"count": len(rows)}, "results": rows}
        return fetch.TransportResponse(200, {"content-type": "application/json"}, json.dumps(body).encode(), url,
                                       False, 0)


def test_rebuild_abstract_places_words_by_position():
    """Requirement 34.6: the abstract comes back from the inverted index in position order."""
    assert rebuild_abstract({"b": [1, 3], "a": [0], "c": [2]}) == "a b c b"
    assert rebuild_abstract(None) == ""


def test_settings_and_profile_checks():
    """Requirements 14.5, 34.2, 34.3."""
    adapter = PapersAdapter()
    assert adapter.check_settings({"seeds": ["arxiv:1706.03762"]}) == []
    problems = adapter.check_settings({"seeds": ["W1"], "follow_citations": 3, "source_by": "editor", "x": 1})
    assert len(problems) == 4
    assert adapter.check_settings({}) == ["adapter.seeds: set seeds, or search = true, or both"]
    bad = {"key": "o", "kind": "index", "api": {"base_url": "http://x", "per_page": 500, "api_key": "YOUR_API_KEY"}}
    assert len(adapter.check_profile(bad, PROFILE)) == 3


def test_papers_run_end_to_end(tmp_path, monkeypatch, capsys):
    """Requirements 34.4-34.14: seed, references and citing papers collected; references resolved by external id;
    tone and language skipped; no tone on any document (Property 33)."""
    fake = FakeOpenAlex()
    monkeypatch.setattr(fetch, "UrllibTransport", lambda: fake)
    monkeypatch.setattr(fetch.SystemClock, "sleep", lambda self, s: None)
    sources = tmp_path / "sources"
    sources.mkdir()
    shutil.copy(PROFILE, sources / "openalex.toml")
    (tmp_path / "base.toml").write_text('[model]\nprovider = "fake"\n\n[adapter]\nseeds = ["openalex:W1"]\n',
                                        encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"

    def cli(*argv: str) -> dict:
        code = main(["--json", "--runs-dir", str(runs), *argv])
        envelope = json.loads(capsys.readouterr().out)
        assert code == ExitCode.OK, (argv, envelope)
        return envelope["result"]

    cli("init", "p", "--from-config", str(tmp_path / "base.toml"), "--adapter", "papers", "--topic", "t",
        "--subject", "Transformer", "--start", "2010-01-01", "--end", "2020-12-31", "--sources", "openalex")
    result = cli("run", "p")
    statuses = {s["stage"]: s["status"] for s in result["stages"]}
    assert statuses["tone"] == "skipped" and statuses["language"] == "skipped"
    assert all("mailto" not in u and "api_key" not in u for u in fake.urls)
    store = open_store(graph_path(runs / "p"), read_only=True)
    try:
        rels = store.read("graph_relationships")
        nodes = store.read("graph_nodes")
    finally:
        store.close()
    docs = {dict(n["properties"])["id"]: dict(n["properties"]) for n in nodes if n["label"] == "Document"}
    assert len(docs) == 5
    cites = [r for r in rels if r["type"] == "CITES"]
    assert len(cites) == 6 and all(dict(r["properties"])["kind"] == "reference" for r in cites)
    assert all(dict(r["properties"])["resolution"] == "external_id" for r in cites)
    assert all(d.get("tone") is None for d in docs.values())
    names = {dict(n["properties"])["name"] for n in nodes if n["label"] == "Source"}
    assert {"Ann Lee", "Ed Fox"} <= names


# Seed W10 cites W11, W12 and W13. W11 is highly cited but shares nothing else with the seed; W12 is less cited,
# cites W13 (another of the seed's references) and is cited together with the seed by seven works.
RANKED = {10: work(10, 2020, [11, 12, 13], "A seed paper.", "Ann Lee"),
          11: work(11, 2012, [], "Unrelated.", "Bo Chan") | {"cited_by_count": 5000},
          12: work(12, 2016, [13], "Close.", "Cy Dee") | {"cited_by_count": 10},
          13: work(13, 2014, [], "Shared.", "Di Eng") | {"cited_by_count": 100}}
COCITED = {("W12", "W10"): 7}


class RankingOpenAlex:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url, *, headers, max_bytes, max_redirects, timeout):  # noqa: ANN001, ANN201, ARG002
        self.urls.append(url)
        parts = urllib.parse.urlsplit(url)
        flt = dict(urllib.parse.parse_qsl(parts.query)).get("filter", "")
        if parts.path == "/robots.txt":
            return fetch.TransportResponse(404, {}, b"", url, False, 0)
        if parts.path.startswith("/works/"):
            body = RANKED[int(parts.path.rsplit("/W", 1)[1])]
        elif flt.startswith("openalex_id:"):
            rows = [RANKED[int(i[1:])] for i in flt.removeprefix("openalex_id:").split("|") if int(i[1:]) in RANKED]
            body = {"meta": {"count": len(rows)}, "results": rows}
        else:
            a, b = (p.removeprefix("cites:") for p in flt.split(",")[:2])
            body = {"meta": {"count": COCITED.get((a, b), 0)}, "results": []}
        return fetch.TransportResponse(200, {"content-type": "application/json"}, json.dumps(body).encode(), url,
                                       False, 0)


def _discover(tmp_path, transport, adapter_settings):
    sources = tmp_path / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    shutil.copy(PROFILE, sources / "openalex.toml")
    profile = load_profiles(sources)["openalex"]
    fetcher = Fetcher(CollectSettings(), tmp_path / "cache", 1, clock=FakeClock(), transport=transport)
    window = Window(datetime.date(2010, 1, 1), datetime.date(2020, 12, 31))
    return PapersAdapter().discover(profile, window, Subject("Transformer", ()), CollectSettings(),
                                    RelevanceSettings(), adapter_settings, fetcher, KnownDocuments())


def _pairs(urls: list[str]) -> list[str]:
    return [u for u in urls if ",cites:" in urllib.parse.unquote(u)]


@pytest.mark.parametrize(("raw", "problem"), [
    ({"rank": "pagerank"}, 'adapter.rank: must be "cocitation" or "cited_by"'),
    ({"max_rank_queries": -1}, "adapter.max_rank_queries"),
    ({"max_rank_queries": True}, "adapter.max_rank_queries"),
    ({"max_rank_queries": 1.5}, "adapter.max_rank_queries"),
])
def test_rank_settings_are_checked(raw, problem):
    """Requirements 9.1, 9.4: rank is cocitation or cited_by; max_rank_queries is a whole number of 0 or more."""
    adapter = PapersAdapter()
    assert adapter.check_settings({"seeds": ["openalex:W1"], "rank": "cited_by", "max_rank_queries": 0}) == []
    problems = adapter.check_settings({"seeds": ["openalex:W1"], **raw})
    assert len(problems) == 1 and problems[0].startswith(problem)


def test_cocitation_ranks_a_closely_linked_reference_first(tmp_path):
    """Requirements 9.2, 9.3: co-citation keeps the less cited, closely linked reference; cited_by keeps the most
    cited one."""
    base = {"seeds": ["openalex:W10"], "max_references": 1, "follow_citations": 0}
    fake = RankingOpenAlex()
    found = _discover(tmp_path / "a", fake, base)
    assert [c.canonical_url for c in found.candidates] == ["https://openalex.org/W10", "https://openalex.org/W12"]
    assert len(_pairs(fake.urls)) == 3
    plain = RankingOpenAlex()
    found = _discover(tmp_path / "b", plain, base | {"rank": "cited_by"})
    assert [c.canonical_url for c in found.candidates] == ["https://openalex.org/W10", "https://openalex.org/W11"]
    assert _pairs(plain.urls) == []


def test_max_rank_queries_zero_sends_no_count_request(tmp_path):
    """Requirement 9.5: with max_rank_queries = 0 no co-citation count is requested and the report says so."""
    fake = FakeOpenAlex()
    found = _discover(tmp_path, fake, {"seeds": ["openalex:W1"], "max_rank_queries": 0})
    assert _pairs(fake.urls) == []
    notes = {m.method: m.notes for m in found.methods}
    assert notes["references"] == ["2 candidates ranked without co-citation counts (max_rank_queries reached)"]
    assert notes["citing"] == ["2 candidates ranked without co-citation counts (max_rank_queries reached)"]
    assert len(found.candidates) == 5