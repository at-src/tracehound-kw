"""Graph rows built by collection: Document and Source rows with every field the upsert queries read.

Each row carries every key ``upsert_documents`` or ``upsert_sources`` reads,
with ``None`` for a value that is not known, so a missing value never clears a
stored one. Document rows never carry a document's full text (Requirement 13.1).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any

DOCUMENT_ROW_FIELDS: tuple[str, ...] = (
    "id", "status", "counted", "type", "text_status", "reason", "url", "canonical_url", "external_ids",
    "profile", "date", "published_at", "date_estimated", "headline", "headline_rebuilt", "summary", "authors",
    "venue", "found_by", "access", "generation", "copies", "copy_sources", "copy_urls", "earliest_copy_at",
    "subject_mentions", "word_count", "embedding",
)

SOURCE_ROW_FIELDS: tuple[str, ...] = ("key", "name", "region", "kind", "in_corpus", "access_status", "access_note")


def document_row(**values: Any) -> dict[str, Any]:
    """A Document row: the given values, ``None`` for every other field. Unknown fields are refused."""
    unknown = sorted(set(values) - set(DOCUMENT_ROW_FIELDS))
    if unknown:
        raise ValueError(f"not Document row fields: {', '.join(unknown)}")
    return {name: values.get(name) for name in DOCUMENT_ROW_FIELDS}


def source_row(value: Any, **overrides: Any) -> dict[str, Any]:
    """A Source row from a mapping, a dataclass or any value with the Source fields as attributes."""
    if isinstance(value, Mapping):
        data = dict(value)
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        data = dataclasses.asdict(value)
    else:
        data = {name: getattr(value, name, None) for name in SOURCE_ROW_FIELDS}
    data.update(overrides)
    row = {name: data.get(name) for name in SOURCE_ROW_FIELDS}
    row["in_corpus"] = bool(row["in_corpus"]) if row["in_corpus"] is not None else False
    return row


__all__ = ["DOCUMENT_ROW_FIELDS", "SOURCE_ROW_FIELDS", "document_row", "source_row"]
