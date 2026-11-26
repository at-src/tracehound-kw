"""Small synthetic graphs for the report tests, written through the package's own write queries.

Values that later stages set (CARRIES.how) are set by one test-only write, as in the coverage tests.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from tracehound.collect.completeness import COUNT_FIELDS
from tracehound.collect.rows import document_row
from tracehound.config import ReportSettings
from tracehound.graph.interface import GraphStore

SET_HOW = ("UNWIND $rows AS r MATCH (:Document {id: r.doc})-[k:CARRIES]->(:Claim {key: r.claim}) "
           "SET k.how = r.how")

NOUNS = {"document": ("story", "stories"), "source": ("outlet", "outlets")}
ALL = ("citations", "claims", "resolution", "tone", "language", "rank", "timeline", "event", "statements",
       "region", "findings")
FAKE = ("citations", "claims", "resolution", "rank", "timeline", "findings")
SETTINGS = ReportSettings(min_n=1)


def build(store: GraphStore, *, sources: Mapping[str, str | None], docs: Mapping[str, Mapping[str, Any]],
          carries: Iterable[tuple[str, str, str | None]] = (), cites: Iterable[tuple[str, str]] = (),
          analyses: Sequence[str] = ALL, event: str | None = None, topic: str = "the pier vote",
          statements: Iterable[Mapping[str, Any]] = (), mentions: Iterable[tuple[str, str, str]] = (),
          texts: Mapping[str, str] | None = None, sentences: Mapping[str, str] | None = None,
          run: Mapping[str, Any] | None = None) -> None:
    """Sources ``{key: region}``; docs ``{id: {source, date, summary, text_status, tone, ...}}``; carries
    ``(doc, claim, how)``; cites ``(from, to)``; mentions ``(doc, statement, via)``."""
    store.ensure_schema()
    store.write("upsert_sources", [{"key": k, "in_corpus": True, "name": k.upper(), "region": r, "kind": "outlet",
                                    "access_status": None, "access_note": None} for k, r in sorted(sources.items())])
    store.write("upsert_documents", [
        document_row(id=i, status="ok", counted=d.get("counted", True), type=d.get("type", "article"),
                     date=d.get("date"), published_at=d.get("published_at"),
                     date_estimated=d.get("estimated", False), headline=d.get("headline", f"Headline {i}"),
                     summary=d.get("summary"), text_status=d.get("text_status", "full"),
                     url=f"https://{d['source']}.test/{i}", copies=0, found_by=d.get("found_by"),
                     access=d.get("access"))
        for i, d in sorted(docs.items())])
    store.write("upsert_published", [{"source_key": d["source"], "document_id": i} for i, d in sorted(docs.items())])
    carries = list(carries)
    claims = sorted({c for _, c, _ in carries})
    if claims:
        store.write("upsert_claims", [{"key": c, "label": f"claim {c}", "groups": [], "generation": 1}
                                      for c in claims])
        store.write("upsert_carries", [{"doc_id": d, "claim_key": c, "sentence_indexes": [0], "quotes": [f"q {d}"]}
                                       for d, c, _ in carries])
        store._committed(SET_HOW, {"rows": [{"doc": d, "claim": c, "how": h} for d, c, h in carries]}, "test")  # noqa: SLF001
    cites = list(cites)
    if cites:
        store.write("upsert_cites_doc", [{"from_id": a, "to_id": b, "kind": "link", "resolution": "url",
                                          "evidence": "e", "count": 1, "sentence_indexes": [], "later": False}
                                         for a, b in cites])
    tones = [{"id": i, "tone": float(d["tone"]), "tone_raters": 3, "tone_spread": 0,
              "tone_scores": [int(d["tone"])] * 3} for i, d in sorted(docs.items()) if d.get("tone") is not None]
    if tones:
        store.write("set_tone", tones)
    statements = list(statements)
    if statements:
        store.write("upsert_statements", [{"key": s["key"], "label": s["label"], "date": s["date"],
                                           "primary_id": None, "patterns": []} for s in statements])
    mentions = list(mentions)
    if mentions:
        store.write("upsert_mentions", [{"doc_id": d, "statement": s, "via": v, "sentence_indexes": [0]}
                                        for d, s, v in mentions])
    if texts:
        store.write("upsert_texts", [{"doc_id": i, "text": t} for i, t in sorted(texts.items())])
    if sentences:
        store.write("upsert_sentences", [{"key": f"{i}:0", "doc_id": i, "index": 0, "text": t, "published_at": None,
                                          "embedding": [0.0] * 255 + [1.0]} for i, t in sorted(sentences.items())])
    props = {"name": "demo", "generation": 1, "adapter": "fake", "domain": "news", "topic": topic,
             "subject": "Harbour Board", "window_start": "2025-03-01", "window_end": "2025-03-31",
             "timezone": "UTC", "event_date": event, "analyses_ran": list(analyses), "analyses_skipped": "{}",
             "archive_fallback": False, "seed_urls": []}
    props.update(run or {})
    store.run("upsert_run", {"id": "demo-g0001", "props": props})


def completeness(store: GraphStore, key: str, **counts: int) -> None:
    """Set completeness counts on Source ``key`` (every other count 0)."""
    row: dict[str, Any] = dict.fromkeys(COUNT_FIELDS, 0)
    row.update(counts)
    row.update({"key": key, "unreadable_reasons": "{}", "found_by_counts": "{}", "discovery": "[]",
                "access_status": None, "access_note": None, "archive_fallback": False})
    store.write("set_completeness", [row])
