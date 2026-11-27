"""Headline findings chosen by rules (Requirements 27.5-27.7, 39.x).

A rule names a report section (or one of its parts, ``"section.part"``), how
to pick a row from it, the figures to copy from that row and the templates in
``report/site/text.json`` that turn them into sentences. ``choose_findings``
tries the rules by priority, then key, and keeps a finding only when its
section is in the report, every condition holds and every figure's base
reaches the rule's ``min_base`` (``report.min_n`` when the rule sets none). It
stops at ``report.max_findings``.

Every figure keeps the query and parameters it came from, its count and its
base. A share is written "12 of 40 stories (30%)", the percentage rounded half
away from zero; a score is written with two decimals. When fewer than 80% of
the documents found were read in full, each sentence with a figure says so.

The shipped rules are in ``report/findings.toml``. A run may name its own
rules file with ``report.findings_rules``; it replaces the shipped rules and
is checked the same way: a file that cannot be read, is not valid TOML, names
a template that does not exist or holds a word the report wording rules
exclude is refused with USAGE naming the file and the first failing rule and
field.
"""

from __future__ import annotations

import json
import re
import string
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from importlib import resources
from pathlib import Path
from typing import Any

from tracehound.config import ReportSettings
from tracehound.errors import UsageError

RULES_FILE = "findings.toml"
TEXT_FILE = "text.json"
PARTIAL_THRESHOLD = Fraction(4, 5)   # under 80% of found documents read in full is partial data

# Words the report wording rules exclude for coverage, matched as whole words in any case.
BANNED = re.compile(r"(?<!\w)(?:campaigns?|smears?|coordinated|hit[\s-]+pieces?|propaganda|misinformation"
                    r"|agendas?|bias(?:ed|es)?)(?!\w)", re.IGNORECASE)
SELECT = re.compile(r"^(?:first|each|(?:max|min):[A-Za-z_][\w.@]*|where:[A-Za-z_][\w.@]*=.*)$")
OPS = (">=", ">", "<=", "<", "==", "!=")
NOUN_PLACEHOLDERS = ("document_noun", "documents_noun", "source_noun", "sources_noun", "topic")
RULE_KEYS = frozenset({"key", "priority", "section", "select", "title", "details", "fields", "conditions",
                       "figures", "min_base", "partial_clause"})
FIGURE_KEYS = frozenset({"count", "value", "base", "noun", "qualifier"})


@dataclass(frozen=True)
class FigureSpec:
    """One figure: a share (``count`` over ``base``) or a value (``value``, with an optional ``base``)."""

    name: str
    count: str | None = None
    value: str | None = None
    base: str | None = None
    noun: str = "documents"
    qualifier: str | None = None


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: Any


@dataclass(frozen=True)
class FindingRule:
    """One headline finding rule (Requirement 27.5)."""

    key: str
    priority: int
    section: str                      # "section" or "section.part"
    select: str                       # "first", "each", "max:<f>", "min:<f>", "where:<f>=<v>"
    title: str                        # template key in text.json "findings"
    details: tuple[str, ...]
    figures: tuple[FigureSpec, ...] = ()
    fields: Mapping[str, str] = field(default_factory=dict)
    conditions: tuple[Condition, ...] = ()
    min_base: int | None = None
    partial_clause: bool = True


# ---------------------------------------------------------------------------
# Text and rules files
# ---------------------------------------------------------------------------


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


def _fail(file: str, where: str, problem: str) -> UsageError:
    return UsageError(f"findings rules {file}: {where}: {problem}", code="usage.findings_rules",
                      field="report.findings_rules")


def _check_template(file: str, where: str, key: Any, text: Mapping[str, Any], allowed: set[str]) -> None:
    templates = text.get("findings", {})
    if not isinstance(key, str) or key not in templates:
        raise _fail(file, where, f"template {key!r} does not exist in {TEXT_FILE}")
    template = templates[key]
    word = banned_word(template)
    if word is not None:
        raise _fail(file, where, f"template {key!r} uses {word!r}, which report wording excludes")
    if "!" in template or "?" in template:
        raise _fail(file, where, f"template {key!r} holds an exclamation mark or a question mark")
    for name in placeholders(template):
        if name not in allowed:
            raise _fail(file, where, f"template {key!r} uses {{{name}}}, which is neither a figure nor a field")


def _rule(raw: Any, index: int, file: str, text: Mapping[str, Any], sections: Mapping[str, Sequence[str]],
          seen: set[str]) -> FindingRule:
    where = f"rule {index + 1}"
    if not isinstance(raw, dict):
        raise _fail(file, where, "must be a table")
    key = raw.get("key")
    if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9_]{1,40}", key):
        raise _fail(file, f"{where}: key", "must be 1 to 40 lowercase letters, digits or '_'")
    where = f"rule {key!r}"
    if key in seen:
        raise _fail(file, f"{where}: key", "is used by an earlier rule")
    for name in sorted(raw):
        if name not in RULE_KEYS:
            raise _fail(file, f"{where}: {name}", "is not a rule field")
    for name, value in _strings(raw):
        word = banned_word(value)
        if word is not None:
            raise _fail(file, f"{where}: {name}", f"uses {word!r}, which report wording excludes")
    priority = raw.get("priority")
    if not isinstance(priority, int) or isinstance(priority, bool):
        raise _fail(file, f"{where}: priority", "must be an integer")
    section = raw.get("section")
    if not isinstance(section, str):
        raise _fail(file, f"{where}: section", "must be a string")
    head, _, part = section.partition(".")
    if head not in sections or (part and part not in sections[head]):
        raise _fail(file, f"{where}: section", f"{section!r} is not a report section or part")
    select = raw.get("select")
    if not isinstance(select, str) or not SELECT.fullmatch(select):
        raise _fail(file, f"{where}: select", "must be first, each, max:<field>, min:<field> or where:<field>=<value>")
    min_base = raw.get("min_base")
    if min_base is not None and (not isinstance(min_base, int) or isinstance(min_base, bool) or min_base < 0):
        raise _fail(file, f"{where}: min_base", "must be a non-negative integer")
    partial = raw.get("partial_clause", True)
    if not isinstance(partial, bool):
        raise _fail(file, f"{where}: partial_clause", "must be true or false")

    fields_raw = raw.get("fields", {})
    if not isinstance(fields_raw, dict) or not all(isinstance(v, str) and v for v in fields_raw.values()):
        raise _fail(file, f"{where}: fields", "must be a table of template names to row fields")
    figures = _figures(raw.get("figures", {}), file, where, text)
    conditions = _conditions(raw.get("conditions", []), file, where)

    allowed = set(fields_raw) | {f.name for f in figures} | set(NOUN_PLACEHOLDERS)
    clash = set(fields_raw) & {f.name for f in figures}
    if clash:
        raise _fail(file, f"{where}: fields", f"{sorted(clash)[0]!r} is also a figure name")
    _check_template(file, f"{where}: title", raw.get("title"), text, allowed)
    details = raw.get("details", [])
    if not isinstance(details, list) or not details:
        raise _fail(file, f"{where}: details", "must be a non-empty list of template keys")
    for i, detail in enumerate(details):
        _check_template(file, f"{where}: details[{i}]", detail, text, allowed)
    return FindingRule(key=key, priority=priority, section=section, select=select, title=raw["title"],
                       details=tuple(details), figures=figures, fields=dict(fields_raw), conditions=conditions,
                       min_base=min_base, partial_clause=partial)


def _strings(value: Any, path: str = "") -> list[tuple[str, str]]:
    if isinstance(value, str):
        return [(path or "value", value)]
    if isinstance(value, dict):
        return [hit for k, v in sorted(value.items()) for hit in _strings(v, f"{path}.{k}" if path else str(k))]
    if isinstance(value, list):
        return [hit for i, v in enumerate(value) for hit in _strings(v, f"{path}[{i}]")]
    return []


def _figures(raw: Any, file: str, where: str, text: Mapping[str, Any]) -> tuple[FigureSpec, ...]:
    if not isinstance(raw, dict):
        raise _fail(file, f"{where}: figures", "must be a table")
    out = []
    nouns = set(text.get("nouns", {})) | {"documents", "sources"}
    for name in sorted(raw):
        spec = raw[name]
        at = f"{where}: figures.{name}"
        if not isinstance(spec, dict) or set(spec) - FIGURE_KEYS:
            raise _fail(file, at, f"must be a table with keys from {', '.join(sorted(FIGURE_KEYS))}")
        if ("count" in spec) == ("value" in spec):
            raise _fail(file, at, "must name exactly one of count or value")
        if "count" in spec and "base" not in spec:
            raise _fail(file, at, "a count needs a base")
        if not all(isinstance(spec[k], str) and spec[k] for k in spec):
            raise _fail(file, at, "every entry must be a non-empty string")
        noun = spec.get("noun", "documents")
        if noun not in nouns:
            raise _fail(file, f"{at}.noun", f"{noun!r} is not documents, sources or a noun in {TEXT_FILE}")
        out.append(FigureSpec(name=name, count=spec.get("count"), value=spec.get("value"), base=spec.get("base"),
                              noun=noun, qualifier=spec.get("qualifier")))
    return tuple(out)


def _conditions(raw: Any, file: str, where: str) -> tuple[Condition, ...]:
    if not isinstance(raw, list):
        raise _fail(file, f"{where}: conditions", "must be a list of tables")
    out = []
    for i, item in enumerate(raw):
        at = f"{where}: conditions[{i}]"
        if not isinstance(item, dict) or set(item) != {"field", "op", "value"}:
            raise _fail(file, at, "must have exactly field, op and value")
        if not isinstance(item["field"], str) or item["op"] not in OPS:
            raise _fail(file, at, f"op must be one of {', '.join(OPS)}")
        out.append(Condition(item["field"], item["op"], item["value"]))
    return tuple(out)


def load_rules(path: Path | None, text: Mapping[str, Any]) -> list[FindingRule]:
    """The finding rules from ``path``, or the shipped ``report/findings.toml`` when ``path`` is ``None``.

    Raises ``UsageError`` naming the file and the first failing rule and field
    (Requirement 27.6).
    """
    from tracehound.report.export import section_parts  # noqa: PLC0415  (export imports this module)

    if path is None:
        file = RULES_FILE
        raw_bytes = resources.files("tracehound.report").joinpath(RULES_FILE).read_bytes()
    else:
        file = str(path)
        try:
            raw_bytes = Path(path).read_bytes()
        except OSError as exc:
            raise _fail(file, "file", f"cannot be read: {exc.strerror or exc}") from None
    try:
        data = tomllib.loads(raw_bytes.decode("utf-8"))
    except UnicodeDecodeError:
        raise _fail(file, "file", "is not valid UTF-8") from None
    except tomllib.TOMLDecodeError as exc:
        raise _fail(file, "file", f"is not valid TOML: {exc}") from None
    rules_raw = data.get("rules")
    if not isinstance(rules_raw, list):
        raise _fail(file, "rules", "must be an array of tables ([[rules]])")
    sections = section_parts()
    seen: set[str] = set()
    rules = []
    for index, raw in enumerate(rules_raw):
        rule = _rule(raw, index, file, text, sections, seen)
        seen.add(rule.key)
        rules.append(rule)
    return sorted(rules, key=lambda r: (r.priority, r.key))


# ---------------------------------------------------------------------------
# Number wording
# ---------------------------------------------------------------------------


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
        # Each name once: two first documents from the same source name it once.
        return join_list(list(dict.fromkeys(_plain(v, text) for v in value)), text)
    return str(value)


# ---------------------------------------------------------------------------
# Choosing findings
# ---------------------------------------------------------------------------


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


def _lookup(row: Mapping[str, Any], part: Mapping[str, Any], path: str) -> Any:
    """A row field, or with ``@`` a path into the section or part object."""
    if path.startswith("@"):
        return _get(part, path[1:])
    return _get(row, path)


def _source_of(part: Mapping[str, Any], path: str) -> tuple[str | None, dict[str, Any]]:
    """The query and parameters a figure comes from."""
    if path.startswith("@"):
        holder = _get(part, path[1:].split(".")[0])
        if isinstance(holder, Mapping) and "query" in holder:
            return holder.get("query"), dict(holder.get("params") or {})
    return part.get("query"), dict(part.get("params") or {})


def _compare(left: Any, op: str, right: Any) -> bool:
    if op == "==":
        return left == right
    if op == "!=":
        return left != right
    if left is None or isinstance(left, (str, bool)) or not isinstance(left, (int, float)):
        return False
    return {">=": left >= right, ">": left > right, "<=": left <= right, "<": left < right}[op]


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


def _select(rows: Sequence[Mapping[str, Any]], select: str, part: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    if not rows:
        return []
    if select == "first":
        return [rows[0]]
    if select == "each":
        return list(rows)
    kind, _, rest = select.partition(":")
    if kind in ("max", "min"):
        valued = [(r, _lookup(r, part, rest)) for r in rows]
        valued = [(r, v) for r, v in valued if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if not valued:
            return []
        best = max(v for _, v in valued) if kind == "max" else min(v for _, v in valued)
        return [next(r for r, v in valued if v == best)]   # ties: the first row in query order
    name, _, wanted = rest.partition("=")
    return [r for r in rows if str(_lookup(r, part, name)) == wanted][:1]


def partial_data(sections: Mapping[str, Any]) -> tuple[bool, int, int]:
    """Whether fewer than 80% of the documents found were read in full, with read_full and found."""
    totals = _part(sections, "limits.completeness_totals")
    rows = (totals or {}).get("rows") or []
    if not rows:
        return False, 0, 0
    full, found = int(rows[0].get("read_full") or 0), int(rows[0].get("found") or 0)
    return (found > 0 and Fraction(full, found) < PARTIAL_THRESHOLD), full, found


def choose_findings(sections: Mapping[str, Any], run: Mapping[str, Any], rules: Sequence[FindingRule],
                    settings: ReportSettings, text: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The headline findings for a report, at most ``settings.max_findings`` (Requirements 27.5-27.7).

    ``sections`` is the report's sections object; ``run`` its run block, whose
    ``nouns`` and ``topic`` fill the noun and topic placeholders.
    """
    limit = max(0, min(12, int(settings.max_findings)))
    nouns = {"documents": tuple(run["nouns"]["document"]), "sources": tuple(run["nouns"]["source"])}
    names = {"document_noun": nouns["documents"][0], "documents_noun": nouns["documents"][1],
             "source_noun": nouns["sources"][0], "sources_noun": nouns["sources"][1],
             "topic": f'"{run.get("topic") or ""}"'}
    partial, read_full, found = partial_data(sections)
    clause = text["partial_clause"].format(
        read_full=share_text(read_full, found, "documents", nouns, text)) if partial else ""
    out: list[dict[str, Any]] = []
    for rule in sorted(rules, key=lambda r: (r.priority, r.key)):
        if len(out) >= limit:
            break
        part = _part(sections, rule.section)
        if part is None:
            continue
        min_base = settings.min_n if rule.min_base is None else rule.min_base
        for row in _select(part.get("rows") or [], rule.select, part):
            if len(out) >= limit:
                break
            finding = _finding(rule, part, row, min_base, nouns, names, clause, text)
            if finding is not None:
                out.append(finding)
    return out


def _finding(rule: FindingRule, part: Mapping[str, Any], row: Mapping[str, Any], min_base: int,
             nouns: Mapping[str, Sequence[str]], names: Mapping[str, str], clause: str,
             text: Mapping[str, Any]) -> dict[str, Any] | None:
    if not all(_compare(_lookup(row, part, c.field), c.op, c.value) for c in rule.conditions):
        return None
    figures: dict[str, dict[str, Any]] = {}
    values = dict(names)
    for spec in rule.figures:
        base = _lookup(row, part, spec.base) if spec.base else None
        if spec.base and base is not None and int(base) < min_base:
            return None
        query, params = _source_of(part, spec.value or spec.count or "")
        entry: dict[str, Any] = {"query": query, "params": params, "base": base, "noun": spec.noun,
                                 "field": spec.count or spec.value, "base_field": spec.base}
        if spec.count is not None:
            count = _lookup(row, part, spec.count)
            if count is None or base is None:
                return None
            entry["count"] = count
            entry["percent"] = percent(count, base) if base else None
            entry["text"] = share_text(count, base, spec.noun, nouns, text, spec.qualifier)
        else:
            value = _lookup(row, part, spec.value or "")
            entry["value"] = value
            entry["text"] = value_text(value, base, spec.noun, nouns, text, spec.qualifier)
        figures[spec.name] = entry
        values[spec.name] = entry["text"]
    for name, path in rule.fields.items():
        values[name] = _plain(_lookup(row, part, path), text)
    templates = text["findings"]
    title = templates[rule.title].format(**values)
    details = []
    for key in rule.details:
        sentence = templates[key].format(**values)
        uses_figure = any(name in figures for name in placeholders(templates[key]))
        if uses_figure and clause and rule.partial_clause:
            sentence += clause
        details.append(as_sentence(sentence))
    return {"key": rule.key, "section": rule.section, "title": title, "details": details, "figures": figures,
            "partial_data": bool(clause) and rule.partial_clause}


def as_sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith(".") else text + "."


__all__ = ["BANNED", "Condition", "as_sentence", "FigureSpec", "FindingRule", "banned_word", "choose_findings", "join_list",
           "load_rules", "load_text", "noun_for", "partial_data", "percent", "placeholders", "score",
           "share_text", "value_text"]
