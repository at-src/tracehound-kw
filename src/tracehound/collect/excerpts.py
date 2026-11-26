"""Word trimming for text shown on report pages.

The graph stores headlines, summaries and quotes as extracted, uncut. A
report page that shows a short summary cuts it with ``trim_words`` to
``report.summary_words`` words.
"""

from __future__ import annotations

ELLIPSIS = "\u2026"
_TRAILING = " \t\n,;:-\u2013\u2014"


def trim_words(text: str, n: int) -> str:
    """``text`` cut to at most ``n`` words at a word boundary, with one "…" appended when shortened;
    whitespace runs in a shortened text become single spaces. A text within the limit is returned
    unchanged apart from trimming."""
    text = (text or "").strip()
    if n <= 0:
        return ""
    words = text.split()
    if len(words) <= n:
        return text
    cut = " ".join(words[:n]).rstrip(_TRAILING).rstrip(ELLIPSIS).rstrip(_TRAILING)
    return cut + ELLIPSIS


__all__ = ["ELLIPSIS", "trim_words"]
