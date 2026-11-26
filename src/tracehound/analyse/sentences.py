"""Rule-based sentence splitting (Requirements 16.5, 16.6).

A sentence ends at ``.``, ``!`` or ``?`` (with any closing quotes or brackets
that follow) when whitespace and then an upper-case letter, a digit or an
opening quote come next. A full stop does not end a sentence after a common
abbreviation (``Mr.``, ``Dr.``, ``Inc.``), after a dotted abbreviation
(``U.S.``, ``e.g.``) or after a single initial (``J. Smith``). A full stop
inside a number (``3.5``) is never followed by whitespace, so it never splits.
A line break always ends a sentence, so splitting a text gives the same
sentences as splitting each of its lines. Whitespace inside a sentence is
collapsed to single spaces.
"""

from __future__ import annotations

import re

ABBREVIATIONS: frozenset[str] = frozenset({
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "sen", "rep", "gov", "gen", "col", "capt", "lt",
    "sgt", "rev", "hon", "pres", "supt", "insp", "det", "inc", "ltd", "co", "corp", "plc", "bros", "dept",
    "univ", "assn", "vs", "etc", "approx", "est", "no", "nos", "fig", "vol", "pp", "ave", "rd", "blvd",
    "mt", "ft", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
})

_BOUNDARY = re.compile(r"[.!?]+[\"'\u201d\u2019)\]]*(?=\s+[\"'\u201c\u2018(\[]*[A-Z0-9\u00c0-\u024f])")
_LAST_TOKEN = re.compile(r"(\S+)$")
_DOTTED = re.compile(r"^(?:[A-Za-z]\.){1,}[A-Za-z]?\.?$")


def _is_abbreviation(before: str) -> bool:
    """True when the text before a full stop ends with an abbreviation or an initial."""
    match = _LAST_TOKEN.search(before)
    if not match:
        return False
    token = match.group(1).lstrip("\"'\u201c\u2018([")
    word = token.rstrip(".")
    if word.casefold() in ABBREVIATIONS:
        return True
    if len(word) == 1 and word.isalpha() and word.isupper():
        return True
    return bool(_DOTTED.fullmatch(token + ".")) and "." in token


def _split_line(line: str) -> list[str]:
    text = " ".join(line.split())
    if not text:
        return []
    out: list[str] = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        end = match.end()
        if text[match.start()] == "." and match.group(0).startswith(".") and len(match.group(0).rstrip(
                "\"'\u201d\u2019)]")) == 1 and _is_abbreviation(text[start:match.start()]):
            continue
        piece = text[start:end].strip()
        if piece:
            out.append(piece)
        start = end
    rest = text[start:].strip()
    if rest:
        out.append(rest)
    return out


def split_sentences(text: str) -> tuple[str, ...]:
    """The sentences of ``text`` in order, each with whitespace collapsed; empty for blank text."""
    if not text:
        return ()
    sentences: list[str] = []
    for line in text.splitlines():
        sentences.extend(_split_line(line))
    return tuple(sentences)


__all__ = ["ABBREVIATIONS", "split_sentences"]
