"""Later statements carried by coverage (Requirements 41.1-41.6).

Each ``[[statements]]`` entry names a later statement (a correction, a denial,
a ruling) with a key, a label, a date, an optional primary URL and phrase
patterns. The primary URL is fetched in collect like a ``[primary] urls``
entry, so links to it resolve to its primary document (Requirement 41.2).

A counted document dated on or after the statement's date mentions it when it
has a CITES relationship to the statement's primary document, or when a
pattern matches its headline or one of its sentences as a plain phrase,
case-insensitive and word-bounded (Requirement 41.1). Undated
documents never mention a statement. Each document mentions a statement at
most once, with ``via`` ``link``, ``phrase`` or ``link_and_phrase`` and the
indexes of the matching sentences. No model is used and nothing goes to the
call log.

Statement nodes and MENTIONS relationships are written by the resolve stage;
MENTIONS are removed and written again on every run, and Statement nodes no
longer configured are removed, so the same graph and configuration give the
same nodes and relationships (Requirement 41.3). The
``later_statements`` queries count, per claim and statement, the counted
documents carrying the claim dated on or after the statement and how many of
them mention it (Requirement 41.6).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from tracehound.collect.dedup import canonicalise_url
from tracehound.collect.records import doc_id
from tracehound.graph.interface import GraphStore

Via = Literal["link", "phrase", "link_and_phrase"]


@dataclass(frozen=True)
class Mention:
    """One counted document mentioning one statement."""

    doc_id: str
    statement: str
    via: Via
    sentence_indexes: tuple[int, ...]


def primary_id(statement: Any) -> str | None:
    """The document id of a statement's primary URL (canonicalised as in collect), or ``None``."""
    return doc_id(canonicalise_url(statement.primary_url)) if statement.primary_url else None


def _pattern(phrases: Sequence[str]) -> re.Pattern[str] | None:
    parts = [re.escape(p.strip()) for p in phrases if p and p.strip()]
    if not parts:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)", re.IGNORECASE)


def find_mentions(docs: Sequence[Any], statements: Sequence[Any], store: GraphStore) -> list[Mention]:
    """The mentions of ``statements`` by the counted documents among ``docs`` (Requirements 41.3, 41.4).

    ``docs`` have ``id``, ``headline``, ``sentences`` and ``date``; whether a
    document is counted, and its date, come from the graph (the document's own
    date when the graph has none). Sentence 0 is the headline when it equals
    the headline; a headline match on a document whose sentences do not start
    with it counts as a phrase match without a sentence index. Ordered by
    document id and statement key.
    """
    if not statements:
        return []
    counted = {r["id"]: r.get("date") for r in store.read("counted_documents")}
    targets = {primary_id(s): s.key for s in statements if s.primary_url}
    links: set[tuple[str, str]] = set()
    if targets:
        for row in store.read("statement_link_sources", {"ids": sorted(targets)}):
            links.add((row["from_id"], targets[row["to_id"]]))
    patterns = {s.key: _pattern(s.patterns) for s in statements}
    out: list[Mention] = []
    for doc in sorted(docs, key=lambda d: d.id):
        if doc.id not in counted:
            continue
        day = counted[doc.id] or doc.date
        if not day:
            continue
        sentences = tuple(doc.sentences or ())
        headline = doc.headline or ""
        for st in sorted(statements, key=lambda s: s.key):
            if str(day)[:10] < st.date.isoformat():
                continue
            by_link = (doc.id, st.key) in links
            rx = patterns[st.key]
            indexes: tuple[int, ...] = ()
            by_phrase = False
            if rx is not None:
                indexes = tuple(i for i, text in enumerate(sentences) if text and rx.search(text))
                by_phrase = bool(indexes) or bool(headline and rx.search(headline))
            if by_link and by_phrase:
                via: Via = "link_and_phrase"
            elif by_link:
                via = "link"
            elif by_phrase:
                via = "phrase"
            else:
                continue
            out.append(Mention(doc.id, st.key, via, indexes))
    return out


def statement_rows(statements: Sequence[Any]) -> list[dict[str, Any]]:
    """The ``upsert_statements`` rows, ordered by key."""
    return [{"key": s.key, "label": s.label, "date": s.date.isoformat(), "primary_id": primary_id(s),
             "patterns": list(s.patterns)} for s in sorted(statements, key=lambda s: s.key)]


def write_statements(store: GraphStore, docs: Sequence[Any], statements: Sequence[Any]) -> tuple[int, int]:
    """Write Statement nodes and replace every MENTIONS relationship; returns (statements, mentions).

    Statement nodes whose key is no longer configured are removed with their
    MENTIONS; with no statements none remain (Requirements 41.1, 41.3)."""
    mentions = find_mentions(docs, statements, store) if statements else []
    with store.transaction():
        store.run("delete_mentions")
        store.run("delete_stale_statements", {"keys": sorted(s.key for s in statements)})
        if statements:
            store.write("upsert_statements", statement_rows(statements))
            store.write("upsert_mentions", [{"doc_id": m.doc_id, "statement": m.statement, "via": m.via,
                                             "sentence_indexes": list(m.sentence_indexes)} for m in mentions])
    return len(statements), len(mentions)


__all__ = ["Mention", "find_mentions", "primary_id", "statement_rows", "write_statements"]
