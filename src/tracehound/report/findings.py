"""Report wording shared by the export: text templates, shares, scores and excluded words (Requirement 27.7).

A share is written "12 of 40 stories (30%)", the percentage rounded half away
from zero; a score is written with two decimals. When fewer than 80% of the
documents found were read in full, a sentence with a figure says so.
"""

from __future__ import annotations

import json
import re
import string
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from importlib import resources
from pathlib import Path
from typing import Any

TEXT_FILE = "text.json"
PARTIAL_THRESHOLD = Fraction(4, 5)   # under 80% of found documents read in full is partial data

# Words the report wording rules exclude for coverage, matched as whole words in any case.
BANNED = re.compile(r"(?<!\w)(?:campaigns?|smears?|coordinated|hit[\s-]+pieces?|propaganda|misinformation"
                    r"|agendas?|bias(?:ed|es)?)(?!\w)", re.IGNORECASE)


def load_text(path: Path | None = None) -> dict[str, Any]:
    """The report text templates, ``report/site/text.json`` by default."""
    if path is None:
        raw = resources.files("tracehound.report").joinpath("site", TEXT_FILE).read_text(encoding="utf-8")
    else:
        raw = Path(path).read_text(encoding="utf-8")
    return json.loads(raw)


def banned_word(text: str) -> str | None:
    """The first word the report wording rules exclude found in ``text``, or ``None``."""
    match = BANNED.search(text or "")
    return match.group(0) if match else None


def placeholders(template: str) -> list[str]:
    """The ``{name}`` placeholders of a template, in order."""
    return [name for _, name, _, _ in string.Formatter().parse(template) if name]


def percent(count: int, base: int) -> int:
    """``count`` over ``base`` as a whole percentage, rounded half away from zero."""
    exact = Fraction(int(count) * 100, int(base))
    sign = -1 if exact < 0 else 1
    return sign * int(abs(exact) + Fraction(1, 2))


def score(value: float) -> str:
    """A score with two decimals, rounded half away from zero; never ``-0.00``."""
    text = str(Decimal(repr(float(value))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return "0.00" if text == "-0.00" else text


def noun_for(noun: str, n: int | None, nouns: Mapping[str, Sequence[str]], text: Mapping[str, Any],
             qualifier: str | None = None) -> str:
    """The singular or plural noun for ``n`` (plural unless ``n`` is 1), with its qualifier in front."""
    pair = nouns.get(noun) or text.get("nouns", {}).get(noun) or (noun, noun)
    word = pair[0] if n == 1 else pair[1]
    return f"{qualifier} {word}" if qualifier else word


def share_text(count: int, base: int, noun: str, nouns: Mapping[str, Sequence[str]], text: Mapping[str, Any],
               qualifier: str | None = None) -> str:
    """"12 of 40 stories (30%)"; without the percentage when the base is 0."""
    word = noun_for(noun, base, nouns, text, qualifier)
    figures = text["figures"]
    if not base:
        return figures["share_no_base"].format(count=count, base=base, noun=word)
    return figures["share"].format(count=count, base=base, noun=word, percent=percent(count, base))


def value_text(value: Any, base: int | None, noun: str, nouns: Mapping[str, Sequence[str]],
               text: Mapping[str, Any], qualifier: str | None = None) -> str:
    """"0.31", or "-0.50 (from 12 rated stories)" when the value has a base; the not-measured marker for null."""
    shown = text["markers"]["not_measured"] if value is None else _plain(value, text)
    if base is None:
        return text["figures"]["value_no_base"].format(value=shown)
    return text["figures"]["value"].format(value=shown, base=base, noun=noun_for(noun, base, nouns, text, qualifier))


def join_list(items: Sequence[Any], text: Mapping[str, Any]) -> str:
    """"A", "A and B", "A, B and C"."""
    words = [str(i) for i in items]
    if len(words) <= 1:
        return "".join(words)
    figures = text["figures"]
    return figures["list_comma"].join(words[:-1]) + figures["list_and"] + words[-1]


def _plain(value: Any, text: Mapping[str, Any]) -> str:
    if value is None:
        return text["markers"]["not_measured"]
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return score(value)
    if isinstance(value, (list, tuple)):
        return join_list([_plain(v, text) for v in value], text)
    return str(value)


def _get(data: Any, path: str) -> Any:
    value = data
    for part in path.split("."):
        if isinstance(value, Mapping):
            value = value.get(part)
        elif isinstance(value, (list, tuple)) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def _part(sections: Mapping[str, Any], path: str) -> Mapping[str, Any] | None:
    head, _, part = path.partition(".")
    section = sections.get(head)
    if section is None:
        return None
    if not part:
        return section
    if section.get("part") == part:
        return section
    return (section.get("parts") or {}).get(part)


def partial_data(sections: Mapping[str, Any]) -> tuple[bool, int, int]:
    """Whether fewer than 80% of the documents found were read in full, with read_full and found."""
    totals = _part(sections, "limits.completeness_totals")
    rows = (totals or {}).get("rows") or []
    if not rows:
        return False, 0, 0
    full, found = int(rows[0].get("read_full") or 0), int(rows[0].get("found") or 0)
    return (found > 0 and Fraction(full, found) < PARTIAL_THRESHOLD), full, found


def as_sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith(".") else text + "."


__all__ = ["BANNED", "as_sentence", "banned_word", "join_list", "load_text", "noun_for", "partial_data",
           "percent", "placeholders", "score", "share_text", "value_text"]
