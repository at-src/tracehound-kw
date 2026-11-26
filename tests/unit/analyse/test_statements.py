"""Later statements carried by coverage (Requirements 41.1-41.6)."""

from __future__ import annotations

import dataclasses
import datetime
from types import SimpleNamespace

import pytest

from tracehound.analyse.statements import Mention, find_mentions, primary_id, write_statements
from tracehound.collect.rows import document_row, source_row
from tracehound.config import StatementSpec
from tracehound.graph.interface import open_store
from tests.unit.analyse.test_claims import run  # noqa: F401 (fixture)

PRIMARY_URL = "https://www.court.test/ruling?id=7"
RULING = StatementSpec("ruling", "Court ruling", datetime.date(2025, 3, 3), PRIMARY_URL, ("ruling (no. 7)",))
DENIAL = StatementSpec("denial", "Board denial", datetime.date(2025, 3, 2), None, ("denied",))

# id, source, date, headline, sentences
DOCS = [
    ("d-1", "alpha", "2025-03-04", "Pier vote", ("Pier vote", "Nothing here.")),           # link only
    ("d-2", "alpha", "2025-03-05", "Ruling (No. 7) noted", ("Ruling (No. 7) noted", "It cited RULING (NO. 7).")),
    ("d-3", "beta", "2025-03-06", "Pier", ("Pier", "The ruling (no. 7) stands.")),         # link and phrase
    ("d-4", "beta", "2025-03-01", "Early", ("Early", "ruling (no. 7) and denied")),        # before both dates
    ("d-5", "beta", None, "Undated", ("Undated", "ruling (no. 7) denied")),                # undated
    ("d-6", "beta", "2025-03-07", "Words", ("Words", "undenied rulings (no. 7)s", "Board denied it.")),
]
LINKS = ["d-1", "d-3", "d-4"]
CARRIES = [("d-1", "c-pier"), ("d-2", "c-pier"), ("d-3", "c-pier"), ("d-4", "c-pier"), ("d-6", "c-pier")]


def docs():
    return [SimpleNamespace(id=i, date=day, headline=h, sentences=s) for i, _, day, h, s in DOCS]


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path / "g.rl")
    s.ensure_schema()
    pid = primary_id(RULING)
    s.write("upsert_sources", [source_row({"key": k, "name": k.title(), "in_corpus": True})
                               for k in ("alpha", "beta")])
    s.write("upsert_documents", [document_row(id=i, status="ok", counted=True, type="story", date=day)
                                 for i, _, day, _, _ in DOCS]
            + [document_row(id=pid, status="ok", counted=False, type="primary", url=PRIMARY_URL)])
    s.write("upsert_published", [{"source_key": src, "document_id": i} for i, src, _, _, _ in DOCS])
    s.write("upsert_cites_doc", [{"from_id": f, "to_id": pid, "kind": "link", "resolution": "url", "evidence": "",
                                  "count": 1, "sentence_indexes": [], "later": False} for f in LINKS])
    s.write("upsert_claims", [{"key": "c-pier", "label": "pier", "groups": [], "generation": 1}])
    s.write("upsert_carries", [{"doc_id": d, "claim_key": c, "sentence_indexes": [0], "quotes": []}
                               for d, c in CARRIES])
    yield s
    s.close()


def test_find_mentions(store):
    """Link only, phrase only and both; documents dated before the statement or undated never mention it;
    patterns are literal, case-insensitive and word-bounded; one mention per document and statement
    (Requirements 41.3, 41.4)."""
    assert find_mentions(docs(), [RULING, DENIAL], store) == [
        Mention("d-1", "ruling", "link", ()),
        Mention("d-2", "ruling", "phrase", (0, 1)),
        Mention("d-3", "ruling", "link_and_phrase", (1,)),
        Mention("d-6", "denial", "phrase", (2,)),
    ]


def test_later_statements_counts_and_rerun(store):
    """Per claim and statement: base, mentioning <= base, split by link and phrase, also per source; running
    again gives the same graph (Property 50; Requirements 41.5, 41.6)."""
    assert write_statements(store, docs(), [RULING, DENIAL]) == (2, 4)
    rows = store.read("later_statements", {"limit": 100})
    assert [(r["claim"], r["statement"], r["date"], r["base"], r["mentioning"], r["by_link"], r["by_phrase"])
            for r in rows] == [
        ("c-pier", "denial", "2025-03-02", 4, 1, 0, 1),
        ("c-pier", "ruling", "2025-03-03", 4, 3, 2, 2),
    ]
    by_source = store.read("later_statements_by_source", {"limit": 100})
    assert [(r["statement"], r["source"], r["base"], r["mentioning"]) for r in by_source] == [
        ("denial", "alpha", 2, 0), ("denial", "beta", 2, 1), ("ruling", "alpha", 2, 2), ("ruling", "beta", 2, 1),
    ]
    before = (store.read("graph_nodes"), store.read("graph_relationships"))
    write_statements(store, docs(), [RULING, DENIAL])
    assert (store.read("graph_nodes"), store.read("graph_relationships")) == before


LATE = StatementSpec("late", "Late notice", datetime.date(2025, 4, 1), None, ("notice",))


def test_later_statements_leave_out_rows_without_base(store):
    """A statement dated after every carrier gives no later_statements row and no per-source row
    (Requirement 41.6)."""
    write_statements(store, docs(), [RULING, LATE])
    assert {r["statement"] for r in store.read("later_statements", {"limit": 100})} == {"ruling"}
    assert {r["statement"] for r in store.read("later_statements_by_source", {"limit": 100})} == {"ruling"}


def test_stale_statements_are_removed(store):
    """A statement no longer configured loses its node and MENTIONS; with none configured none remain
    (Requirements 41.1, 41.3)."""
    write_statements(store, docs(), [RULING, DENIAL])
    assert write_statements(store, docs(), [RULING]) == (1, 3)
    statements = [dict(n["properties"])["key"] for n in store.read("graph_nodes") if n["label"] == "Statement"]
    assert statements == ["ruling"]
    assert write_statements(store, docs(), []) == (0, 0)
    assert not [n for n in store.read("graph_nodes") if n["label"] == "Statement"]
    assert not [r for r in store.read("graph_relationships") if r["type"] == "MENTIONS"]


def test_no_statements_writes_nothing(store):
    """Without [[statements]] no Statement node or MENTIONS is written and later_statements is empty
    (Requirement 41.1)."""
    assert write_statements(store, docs(), []) == (0, 0)
    assert not [n for n in store.read("graph_nodes") if n["label"] == "Statement"]
    assert store.read("later_statements", {"limit": 10}) == []


def test_statement_primary_url_is_fetched_in_collect(tmp_path):
    """A statement's primary_url is read once in collect as a primary document whose id is the one links to it
    resolve to (Requirement 41.2)."""
    from tests.fakes.transport import FakeClock, FakeTransport, response  # noqa: PLC0415
    from tests.unit.collect.test_primary import _config  # noqa: PLC0415
    from tracehound.collect.fetch import Fetcher  # noqa: PLC0415
    from tracehound.collect.primary import collect_primary  # noqa: PLC0415
    from tracehound.config import CollectSettings  # noqa: PLC0415

    config = dataclasses.replace(_config(tmp_path, []), statements=(RULING,))
    clock = FakeClock()
    transport = FakeTransport(clock, {PRIMARY_URL: [response(200, b"<title>Ruling</title>")]})
    fetcher = Fetcher(CollectSettings(), tmp_path / "cache", 1, clock=clock, transport=transport)
    [doc] = collect_primary(config, fetcher, 1)
    assert doc.id == primary_id(RULING) and doc.status == "ok" and doc.document["type"] == "primary"
    assert doc.document["canonical_url"] == doc.canonical_url


def test_resolve_records_statements_when_configured(run, monkeypatch, fake_adapter):
    """With a statement configured, resolve writes it, counts mentions and records `statements` as ran
    (Requirements 41.1, 41.3, 41.5)."""
    from tests.fakes.adapter import FAKE_ANALYSES  # noqa: PLC0415
    from tests.unit.analyse.test_claims import run_props, use  # noqa: PLC0415
    from tracehound.errors import ExitCode  # noqa: PLC0415
    from tracehound.model.provider import FakeProvider  # noqa: PLC0415
    from tracehound.runs import CONFIG_NAME  # noqa: PLC0415

    cli, run_dir = run
    with (run_dir / CONFIG_NAME).open("a", encoding="utf-8") as fh:
        fh.write('\n[[statements]]\nkey = "resign"\nlabel = "Chair resigns"\ndate = 2025-03-03\n'
                 'patterns = ["chair resigned"]\n')
    monkeypatch.setattr(fake_adapter, "analyses", FAKE_ANALYSES | {"statements"})
    use(monkeypatch, FakeProvider())
    for stage in ("cite", "claims", "resolve"):
        code, envelope = cli(stage, "demo")
        assert code == ExitCode.OK, envelope["errors"]
    assert (envelope["result"]["statements"], envelope["result"]["mentions"]) == (1, 1)
    assert "statements" in run_props(run_dir)["analyses_ran"]

    config = (run_dir / CONFIG_NAME).read_text(encoding="utf-8")
    (run_dir / CONFIG_NAME).write_text(config.split("\n[[statements]]")[0] + "\n", encoding="utf-8")
    code, envelope = cli("resolve", "demo")
    assert code == ExitCode.OK, envelope["errors"]
    assert (envelope["result"]["statements"], envelope["result"]["mentions"]) == (0, 0)
    from tracehound.runs import graph_path  # noqa: PLC0415
    s = open_store(graph_path(run_dir), read_only=True)
    try:
        assert not [n for n in s.read("graph_nodes") if n["label"] == "Statement"]
    finally:
        s.close()
