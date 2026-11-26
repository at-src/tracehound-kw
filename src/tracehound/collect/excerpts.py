"""Excerpt limits for text stored in the graph (Requirements 13.1-13.8).

The graph holds short excerpts only, never a document's full text. The
summary is a document's first excerpt and is clipped to
``excerpts.max_words`` words. A document holds at most
``excerpts.max_per_document`` excerpts in total; the second is reserved for a
sentence that carries a claim, stored by the claims stage. The headline is
stored as extracted.
"""

from __future__ import annotations

import dataclasses
from typing import TypeVar

from tracehound.config import ExcerptSettings

ELLIPSIS = "\u2026"
_TRAILING = " \t\n,;:-\u2013\u2014"

T = TypeVar("T")


def clip(text: str, max_words: int) -> str:
    """``text`` cut to at most ``max_words`` words at a word boundary, with one "…" appended when
    shortened; whitespace runs become single spaces. A text within the limit is returned unchanged
    apart from trimming (Requirement 13.2)."""
    text = (text or "").strip()
    words = text.split()
    if max_words <= 0:
        return ""
    if len(words) <= max_words:
        return text
    cut = " ".join(words[:max_words]).rstrip(_TRAILING).rstrip(ELLIPSIS).rstrip(_TRAILING)
    return cut + ELLIPSIS


def clip_excerpts(doc: T, settings: ExcerptSettings) -> T:
    """The document with its graph text fields within the excerpt limits (Requirements 13.1-13.8).

    The summary is excerpt 1, clipped to ``max_words``; with ``max_per_document``
    of 0 no excerpt is stored and the summary is empty. The headline is kept
    as extracted. The full text stays on the returned value for local use;
    the graph row builder never writes it.
    """
    summary = getattr(doc, "summary", "") or ""
    clipped = clip(summary, settings.max_words) if settings.max_per_document >= 1 else ""
    return dataclasses.replace(doc, summary=clipped)


__all__ = ["ELLIPSIS", "clip", "clip_excerpts"]
