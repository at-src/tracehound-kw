"""Credit resolution through shared claims and the resolve subcommand (Requirements 4.10, 24.1-24.9)."""

from __future__ import annotations

import pytest

from tracehound.analyse.resolve import ResolutionStats, resolve_credits
from tracehound.collect.rows import document_row, source_row
from tracehound.graph.interface import open_store
from tests.unit.analyse.test_claims import run  # noqa: F401 (fixture)
RUN_ID = "demo-g0001"


def build(path, docs, credits, carries):
    """A hand-built graph. ``docs``: (id, source, date, published_at); ``credits``: (from, source, kind, indexes);
    ``carries``: (doc, claim, indexes)."""
    store = open_store(path)
    store.ensure_schema()
    store.run("upsert_run", {"id": RUN_ID, "props": {"name": "demo", "generation": 1}})
    keys = sorted({d[1] for d in docs} | {c[1] for c in credits})
    store.write("upsert_sources", [source_row({"key": k, "name": k.title(), "in_corpus": True}) for k in keys])
    store.write("upsert_documents", [document_row(id=i, status="ok", counted=True, type="story", date=day,
                                                  published_at=at) for i, _, day, at in docs])
    store.write("upsert_published", [{"source_key": s, "document_id": i} for i, s, _, _ in docs])
    store.write("upsert_cites_source", [
        {"from_id": f, "to_key": s, "kind": k, "resolution": "name", "evidence": f"according to {s}",
         "count": len(ix), "sentence_indexes": list(ix), "later": False} for f, s, k, ix in credits])
    claims = sorted({c[1] for c in carries})
    store.write("upsert_claims", [{"key": c, "label": c, "groups": [], "generation": 1} for c in claims])
    store.write("upsert_carries", [{"doc_id": d, "claim_key": c, "sentence_indexes": list(ix), "quotes": []}
                                   for d, c, ix in carries])
    return store


def cites(store):
    rels = store.read("graph_relationships")
    return sorted((r["from_key"], r["to_key"], r["properties"]["kind"], r["properties"].get("resolution"),
                   tuple(r["properties"].get("sentence_indexes") or ()), r["properties"].get("count"),
                   r["properties"].get("credited_source"), r["properties"].get("evidence"))
                  for r in rels if r["type"] == "CITES")


DOCS = [
    ("d-a1", "alpha", "2025-03-03", "2025-03-03T10:00:00Z"),
    ("d-a2", "alpha", "2025-03-05", None),
    ("d-a3", "alpha", "2025-03-05", None),
    ("d-b1", "beta", "2025-03-02", "2025-03-02T09:00:00Z"),
    ("d-b2", "beta", "2025-03-02", "2025-03-02T08:00:00Z"),   # same day as b1, earlier time
    ("d-b4", "beta", "2025-03-04", "2025-03-04T08:00:00Z"),   # dated after a1
    ("d-b5", "beta", "2025-03-01", "2025-03-01T06:00:00Z"),
    ("d-b6", "beta", "2025-03-01", "2025-03-01T06:00:00Z"),   # same time as b5; b5 wins by id
]
CREDITS = [
    ("d-a1", "beta", "credit", (1, 2, 3, 5)),     # partly resolved
    ("d-a2", "beta", "first_credit", (0,)),       # fully resolved
    ("d-a3", "registry", "credit", (0,)),         # credited source publishes nothing
]
CARRIES = [
    ("d-a1", "c-one", (1,)), ("d-a1", "c-two", (2,)), ("d-a1", "c-three", (3,)),
    ("d-a2", "c-one", (0,)), ("d-a3", "c-one", (0,)),
    ("d-b1", "c-one", (0,)), ("d-b2", "c-one", (4,)), ("d-b4", "c-two", (0,)),
    ("d-b5", "c-three", (0,)), ("d-b6", "c-three", (0,)),
]


@pytest.fixture
def store(tmp_path):
    s = build(tmp_path / "g.rl", DOCS, CREDITS, CARRIES)
    yield s
    s.close()


def test_resolution_and_rerun(store):
    """Resolved, unresolved and partly resolved credits; same-day order by published_at then id; a target dated
    after the citing document is not used; running again changes nothing (Property 32; Requirements 24.1-24.9)."""
    stats = resolve_credits(store)
    assert stats == ResolutionStats(resolved=3, unresolved=3)
    assert cites(store) == [
        ("d-a1", "beta", "credit", "name", (2, 5), 2, None, "according to beta"),
        ("d-a1", "d-b2", "credit", "claim_date", (1,), 1, "beta", "according to beta"),
        ("d-a1", "d-b5", "credit", "claim_date", (3,), 1, "beta", "according to beta"),
        ("d-a2", "d-b2", "first_credit", "claim_date", (0,), 1, "beta", "according to beta"),
        ("d-a3", "registry", "credit", "name", (0,), 1, None, "according to registry"),
    ]
    run = store.read("run_info")[0]
    assert (run["credits_resolved"], run["credits_unresolved"]) == (3, 3)
    before = (store.read("graph_nodes"), store.read("graph_relationships"))
    assert resolve_credits(store) == stats
    assert (store.read("graph_nodes"), store.read("graph_relationships")) == before


def test_ids_limit_resolution(store):
    """Only the credits of the given documents are resolved (Requirement 24.1)."""
    assert resolve_credits(store, ["d-a2"]) == ResolutionStats(resolved=1, unresolved=5)
    assert [c[:2] for c in cites(store) if c[3] == "claim_date"] == [("d-a2", "d-b2")]


def test_resolved_sentences_merge_into_an_existing_edge(store):
    """When the resolved edge already exists, its sentence indexes are merged (union, sorted) and its count
    is their number; resolving again changes nothing (Requirements 24.5, 24.9)."""
    store.write("resolve_credits", [{"from_id": "d-a1", "to_id": "d-b2", "kind": "credit",
                                     "credited_source": "beta", "sentence_indexes": [7, 4]}])
    resolve_credits(store)
    edge = next(c for c in cites(store) if c[:3] == ("d-a1", "d-b2", "credit"))
    assert edge[3:7] == ("claim_date", (1, 4, 7), 3, "beta")
    before = (store.read("graph_nodes"), store.read("graph_relationships"))
    resolve_credits(store)
    store.write("resolve_credits", [{"from_id": "d-a1", "to_id": "d-b2", "kind": "credit",
                                     "credited_source": "beta", "sentence_indexes": [1, 4]}])
    assert (store.read("graph_nodes"), store.read("graph_relationships")) == before


def test_no_credits_is_a_no_op(tmp_path):
    """Without credits nothing changes and both counts are 0 (Requirement 24.8)."""
    s = build(tmp_path / "g.rl", DOCS[:2], [], [("d-a1", "c-one", (0,))])
    try:
        before = cites(s)
        assert resolve_credits(s) == ResolutionStats(0, 0)
        assert cites(s) == before
    finally:
        s.close()


def test_resolve_subcommand_without_credits(run, monkeypatch):
    """`tracehound --json resolve` after cite and claims runs through the stage runner; with no credits it
    changes no edge (Requirements 4.10, 24.8)."""
    from tests.unit.analyse.test_claims import use  # noqa: PLC0415
    from tracehound.errors import ExitCode  # noqa: PLC0415
    from tracehound.model.provider import FakeProvider  # noqa: PLC0415

    cli, _ = run
    use(monkeypatch, FakeProvider())
    code, envelope = cli("resolve", "demo")
    assert code == ExitCode.USAGE and envelope["errors"][0]["code"] == "usage.stage_order"
    for stage in ("cite", "claims"):
        code, envelope = cli(stage, "demo")
        assert code == ExitCode.OK, envelope["errors"]
    code, envelope = cli("resolve", "demo")
    assert code == ExitCode.OK, envelope["errors"]
    assert (envelope["result"]["credits_resolved"], envelope["result"]["credits_unresolved"]) == (0, 0)


def test_resolve_records_only_the_analyses_it_ran(run, monkeypatch, fake_adapter):
    """The resolve stage declares statements too, but until statements are found only resolution is added to
    analyses_ran, even for an adapter that allows statements (Requirements 6.5, 6.7)."""
    from tests.fakes.adapter import FAKE_ANALYSES  # noqa: PLC0415
    from tests.unit.analyse.test_claims import run_props, use  # noqa: PLC0415
    from tracehound.errors import ExitCode  # noqa: PLC0415
    from tracehound.model.provider import FakeProvider  # noqa: PLC0415
    from tracehound.runs import read_manifest  # noqa: PLC0415

    cli, run_dir = run
    monkeypatch.setattr(fake_adapter, "analyses", FAKE_ANALYSES | {"statements"})
    use(monkeypatch, FakeProvider())
    for stage in ("cite", "claims", "resolve"):
        code, envelope = cli(stage, "demo")
        assert code == ExitCode.OK, envelope["errors"]
    ran = run_props(run_dir)["analyses_ran"]
    assert "resolution" in ran and "statements" not in ran
    record = read_manifest(run_dir)["generations"]["1"]["stages"]["resolve"]
    assert record["analyses"] == ["resolution"]
