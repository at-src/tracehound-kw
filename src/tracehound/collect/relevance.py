"""Relevance filter: does a document mention the subject often enough (Requirements 10.1-10.3, 10.6)?

Mentions are word-bounded, case-insensitive matches of the subject's name and
aliases. A headline mention counts twice when ``headline_counts_double`` is
set. Documents reached from a seed, a citation, a link list or an upstream walk
are exempt and always count as relevant.
"""

from __future__ import annotations

from dataclasses import dataclass

from tracehound.collect.records import ExtractedDocument
from tracehound.config import RelevanceSettings, Subject, count_mentions

EXEMPT_FOUND_BY = frozenset({"seed", "citation", "link_list", "upstream"})


@dataclass(frozen=True)
class RelevanceResult:
    relevant: bool
    mentions: int
    headline_mentions: int
    text_mentions: int


def is_exempt(doc: ExtractedDocument) -> bool:
    """True for documents found from a seed, citation, link list or upstream walk."""
    return doc.found_by in EXEMPT_FOUND_BY


def _body(doc: ExtractedDocument) -> str:
    """The text without a leading copy of the headline."""
    text = doc.text or ""
    headline = (doc.headline or "").strip()
    stripped = text.lstrip()
    if headline and stripped.startswith(headline):
        return stripped[len(headline):]
    return text


def _has_keyword(text: str, keyword: str) -> bool:
    return count_mentions(text, Subject(keyword)) > 0


def relevance(doc: ExtractedDocument, subject: Subject, settings: RelevanceSettings) -> RelevanceResult:
    """Count subject mentions in the headline and text and decide relevance."""
    body = _body(doc)
    headline = doc.headline or ""
    headline_mentions = count_mentions(headline, subject)
    text_mentions = count_mentions(body, subject)
    mentions = headline_mentions * (2 if settings.headline_counts_double else 1) + text_mentions
    keywords_ok = (not settings.keywords_any
                   or any(_has_keyword(headline, k) or _has_keyword(body, k) for k in settings.keywords_any))
    relevant = is_exempt(doc) or (mentions >= settings.min_mentions and keywords_ok)
    return RelevanceResult(relevant, mentions, headline_mentions, text_mentions)
