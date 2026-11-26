"""Recall against a link list (Requirements 43.1-43.7)."""

from __future__ import annotations

import datetime
import json

import pytest

from tracehound.collect.link_list import measure_recall, read_link_list
from tracehound.collect.records import KnownDocuments, doc_id
from tracehound.config import Window
from tracehound.errors import UsageError
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path
from tests.unit.collect.test_collect_driver import PROFILES, RECORDS, make_run, props, run_collect, url
from tests.fakes.adapter import FakeRecord

WINDOW = Window(datetime.date(2025, 3, 1), datetime.date(2025, 3, 31))


@pytest.mark.parametrize("name, text, expected", [
    ("list.txt", "# expected\n\nhttps://www.alpha.test/n/1/?utm_source=x\nftp://alpha.test/x\nnot a url\n"
                 "https://other.test/a\nhttps://alpha.test/n/1\n",
     [("https://alpha.test/n/1", "pending"), (None, "invalid"), (None, "invalid"),
      ("https://other.test/a", "out_of_scope"), ("https://alpha.test/n/1", "duplicate")]),
    ("list.csv", "URL,date,source\nhttps://beta.test/n/2,2025-03-02,Beta\nhttps://beta.test/n/3,2025-04-02,\n"
                 "https://beta.test/n/4,soon,\n",
     [("https://beta.test/n/2", "pending"), ("https://beta.test/n/3", "out_of_scope"), (None, "invalid")]),
])
def test_read_link_list_formats(tmp_path, name, text, expected):
    """Text and CSV lists are read; invalid URLs, foreign hosts, dates outside the window and repeats are
    told apart (Requirements 43.1-43.3)."""
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    entries = read_link_list(path, PROFILES, WINDOW)
    assert [(e.canonical_url, e.outcome) for e in entries] == expected
    assert all(e.in_scope == (e.outcome == "pending") for e in entries)


@pytest.mark.parametrize("name, data, problem", [
    ("missing.txt", None, "does not exist"),
    ("latin.txt", "https://alpha.test/caf\xe9\n".encode("latin-1"), "not valid UTF-8"),
    ("nourl.csv", b"link,date\nhttps://alpha.test/n/1,2025-03-02\n", "without a url column"),
    ("big.txt", b"https://alpha.test/n/1\n" * 10, "larger than the size cap"),
])
def test_bad_link_list_is_a_usage_error(tmp_path, name, data, problem):
    """A missing, non-UTF-8, url-less or oversized list raises UsageError naming the path (Requirement 43.6)."""
    path = tmp_path / name
    if data is not None:
        path.write_bytes(data)
    with pytest.raises(UsageError, match=problem) as caught:
        read_link_list(path, PROFILES, WINDOW, max_bytes=100)
    assert str(path) in caught.value.message


def test_measure_recall_rows_sum_to_in_scope(tmp_path):
    """Each in-scope entry is found, seen_not_kept or not_found; per-profile rows and the overall row sum to
    in_scope; a URL added from the list is not found (Requirements 43.4, 43.5)."""
    path = tmp_path / "list.txt"
    path.write_text("\n".join(url("alpha", n) for n in (1, 2, 3, 7)) + "\n" + url("beta", 1) + "\n", encoding="utf-8")
    entries = read_link_list(path, PROFILES, WINDOW)
    known = KnownDocuments(canonical_urls=frozenset({url("alpha", 1), url("beta", 1), url("alpha", 7)}),
                           found_by_url={url("alpha", 1): "listing", url("beta", 1): "listing",
                                         url("alpha", 7): "link_list"})
    records = [{"canonical_url": url("alpha", 2), "outcome": "unreadable:paywall"},
               {"canonical_url": url("alpha", 1), "outcome": "kept"}]
    measured, rows = measure_recall(entries, known, records)
    assert [e.outcome for e in measured] == ["found", "seen_not_kept", "not_found", "not_found", "found"]
    assert measured[1].detail == "unreadable:paywall"
    by = {r.profile: r for r in rows}
    assert (by["alpha"].in_scope, by["alpha"].found, by["alpha"].recall) == (4, 1, 0.25)
    assert by[None].in_scope == 5 and by[None].found == 2
    assert all(r.found + r.seen_not_kept + r.not_found == r.in_scope for r in rows)


def test_add_missing_never_changes_the_figures(tmp_path):
    """--add-missing reads not-found entries as link_list documents after the figures are fixed; neither
    that run nor a rerun changes the figures (Requirements 43.4, 43.7)."""
    hidden = FakeRecord("hidden", url("alpha", "hidden"), "Harbour Board extra", "2025-03-09",
                        "The Harbour Board published its accounts.")
    records = [*RECORDS, hidden]
    path = tmp_path / "list.txt"
    path.write_text(f"{url('alpha', 1)}\n{url('alpha', 2)}\n{hidden.url}\nhttps://other.test/x\n", encoding="utf-8")
    entries = read_link_list(path, PROFILES, WINDOW)

    figures = []
    for add in (False, True, True):
        run_dir = make_run(tmp_path / ("plain" if not add else "added"))
        change, nodes, _ = run_collect(tmp_path, run_dir, records, link_list=entries, link_list_path=path,
                                       add_missing=add)
        figures.append(change.recall)
        runs = props(nodes, "Run")["demo-g0001"]
        assert (runs["linklist_in_scope"], runs["linklist_found"], runs["linklist_out_of_scope"]) == (3, 1, 1)
        assert props(nodes, "Source")["alpha"]["linklist_found"] == 1
    assert figures[0] == figures[1] == figures[2]
    docs = props(nodes, "Document")
    assert docs[doc_id(hidden.url)]["found_by"] == "link_list"
    lines = [json.loads(x) for x in (run_dir / "collect" / "link_list.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["outcome"] for x in lines] == ["found", "seen_not_kept", "not_found", "out_of_scope"]

    store = open_store(graph_path(run_dir), read_only=True)
    try:
        rows = store.read("link_list_recall")
    finally:
        store.close()
    assert [r["key"] for r in rows] == ["alpha"] and rows[0]["in_scope"] == 3
