"""Recall against a link list (Requirements 43.1-43.7).

A link list is a file of document URLs someone expects the run to find: a
``.csv`` file with a ``url`` column (and optional ``date``, ``YYYY-MM-DD``,
and ``source`` columns), or any other file as UTF-8 text with one URL per line,
where blank lines and lines starting with ``#`` are ignored.

Each line is checked: a value that is not an absolute http(s) URL is
``invalid``; a URL whose host belongs to no included profile, or whose listed
date lies outside the window, is ``out_of_scope``; a repeat of an earlier
line's canonical URL is ``duplicate``. Every other line is in scope and is
measured after collection as ``found`` (a collected document or a collapsed
copy that was not itself added from the list), ``seen_not_kept`` (a candidate
with that URL ended with another outcome, named in ``detail``) or
``not_found``. The figures are fixed before ``--add-missing`` reads the
``not_found`` entries, so adding them never changes a figure.

A link list that is missing, cannot be read, is not UTF-8, is larger than the
listing size cap, or is a CSV file without a ``url`` column ends the command
with USAGE before any fetch, and nothing is written.
"""

from __future__ import annotations

import csv
import dataclasses
import datetime
import io
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tracehound.collect.dedup import canonicalise_url
from tracehound.collect.records import KnownDocuments
from tracehound.config import CollectSettings, Window
from tracehound.errors import UsageError

LINK_LIST_FILE = "link_list.jsonl"
FOUND_BY = "link_list"


@dataclass(frozen=True)
class LinkListEntry:
    """One line of a link list and what became of it."""

    line: int
    url: str
    canonical_url: str | None
    profile: str | None
    listed_date: datetime.date | None
    listed_source: str | None
    in_scope: bool
    outcome: str            # invalid | out_of_scope | duplicate | pending | found | seen_not_kept | not_found
    detail: str | None = None

    def as_dict(self) -> dict[str, Any]:
        data = dataclasses.asdict(self)
        data["listed_date"] = self.listed_date.isoformat() if self.listed_date else None
        return data


@dataclass(frozen=True)
class Recall:
    """Recall figures for one profile, or for the whole list when ``profile`` is ``None``."""

    profile: str | None
    in_scope: int
    found: int
    seen_not_kept: int
    not_found: int
    recall: float | None


def _fail(path: Path, problem: str) -> UsageError:
    return UsageError(f"link list '{path}' {problem}", code="usage.link_list", field="link_list")


def _host(url: str) -> str | None:
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


def profile_for_url(canonical_url: str, profiles: Mapping[str, Any]) -> str | None:
    """The key of the profile whose domains hold the URL's host (or a parent of it), by key order."""
    host = _host(canonical_url)
    if not host:
        return None
    for key in sorted(profiles):
        for domain in profiles[key].domains:
            own = _host(canonicalise_url(f"https://{domain.strip()}/"))
            if own and (host == own or host.endswith("." + own)):
                return key
    return None


def _rows(path: Path, text: str) -> list[tuple[int, str, str | None, str | None]]:
    """(line, url, date text, source) for every line that holds a value."""
    if path.suffix.lower() == ".csv":
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
        names = [cell.strip().lower() for cell in header] if header else []
        if "url" not in names:
            raise _fail(path, "is a CSV file without a url column")
        index = {name: names.index(name) for name in ("url", "date", "source") if name in names}

        def cell(row: list[str], name: str) -> str | None:
            i = index.get(name)
            value = row[i].strip() if i is not None and i < len(row) else ""
            return value or None

        out = []
        for row in reader:
            if not any(c.strip() for c in row):
                continue
            out.append((reader.line_num, cell(row, "url") or "", cell(row, "date"), cell(row, "source")))
        return out
    out = []
    for number, raw in enumerate(text.splitlines(), start=1):
        value = raw.strip()
        if value and not value.startswith("#"):
            out.append((number, value, None, None))
    return out


def read_link_list(path: Path, profiles: Mapping[str, Any], window: Window, *,
                   max_bytes: int = CollectSettings().max_listing_bytes) -> list[LinkListEntry]:
    """Read and check a link list against the included profiles and the window (Requirements 43.1-43.3).

    Raises ``UsageError`` naming the path and the problem when the file is
    missing, unreadable, not UTF-8, larger than ``max_bytes`` or a CSV file
    without a ``url`` column.
    """
    path = Path(path)
    if not path.is_file():
        raise _fail(path, "does not exist or is not a file")
    try:
        size = path.stat().st_size
        if size > max_bytes:
            raise _fail(path, f"is larger than the size cap of {max_bytes:,} bytes")
        raw = path.read_bytes()
    except OSError:
        raise _fail(path, "cannot be read") from None
    if len(raw) > max_bytes:
        raise _fail(path, f"is larger than the size cap of {max_bytes:,} bytes")
    try:
        text = raw.decode("utf-8").lstrip("\ufeff")
    except UnicodeDecodeError:
        raise _fail(path, "is not valid UTF-8") from None

    entries: list[LinkListEntry] = []
    seen: dict[str, int] = {}
    for line, url, date_text, source in _rows(path, text):
        parts = urlsplit(url) if "\x00" not in url else None
        try:
            host = parts.hostname if parts is not None else None
        except ValueError:
            host = None
        if parts is None or parts.scheme.lower() not in ("http", "https") or not host:
            entries.append(LinkListEntry(line, url, None, None, None, source, False, "invalid",
                                         "not an absolute http or https URL"))
            continue
        listed: datetime.date | None = None
        if date_text is not None:
            try:
                listed = datetime.date.fromisoformat(date_text)
            except ValueError:
                entries.append(LinkListEntry(line, url, None, None, None, source, False, "invalid",
                                             f"date {date_text!r} is not YYYY-MM-DD"))
                continue
        profile = profile_for_url(canonicalise_url(url), profiles)
        canonical = canonicalise_url(url, profiles[profile] if profile is not None else None)
        if profile is None:
            entries.append(LinkListEntry(line, url, canonical, None, listed, source, False, "out_of_scope",
                                         "host belongs to no included source"))
        elif listed is not None and not window.contains(listed):
            entries.append(LinkListEntry(line, url, canonical, profile, listed, source, False, "out_of_scope",
                                         "listed date outside the window"))
        elif canonical in seen:
            entries.append(LinkListEntry(line, url, canonical, profile, listed, source, False, "duplicate",
                                         f"repeats line {seen[canonical]}"))
        else:
            seen[canonical] = line
            entries.append(LinkListEntry(line, url, canonical, profile, listed, source, True, "pending"))
    return entries


def measure_recall(entries: Sequence[LinkListEntry], known: KnownDocuments,
                   candidate_records: Iterable[Mapping[str, Any]]) -> tuple[list[LinkListEntry], list[Recall]]:
    """Outcome of every in-scope entry and the recall rows, one per profile then the overall row
    (Requirements 43.4, 43.5).

    ``known.canonical_urls`` holds the collected documents' canonical URLs and
    their collapsed copies' URLs; ``known.found_by_url`` maps those URLs to how
    they were found.
    """
    other_outcome: dict[str, str] = {}
    for record in sorted(candidate_records, key=lambda r: (str(r.get("canonical_url")), str(r.get("outcome")))):
        url, outcome = record.get("canonical_url"), record.get("outcome")
        if url and outcome and outcome != "kept":
            other_outcome.setdefault(str(url), str(outcome))
    measured: list[LinkListEntry] = []
    for entry in entries:
        if not entry.in_scope:
            measured.append(entry)
            continue
        url = entry.canonical_url or ""
        if url in known.canonical_urls and known.found_by_url.get(url) != FOUND_BY:
            measured.append(dataclasses.replace(entry, outcome="found", detail=None))
        elif url in other_outcome:
            measured.append(dataclasses.replace(entry, outcome="seen_not_kept", detail=other_outcome[url]))
        else:
            measured.append(dataclasses.replace(entry, outcome="not_found", detail=None))

    def row(profile: str | None, group: list[LinkListEntry]) -> Recall:
        n = len(group)
        found = sum(e.outcome == "found" for e in group)
        return Recall(profile, n, found, sum(e.outcome == "seen_not_kept" for e in group),
                      sum(e.outcome == "not_found" for e in group), found / n if n else None)

    scoped = [e for e in measured if e.in_scope]
    rows = [row(p, [e for e in scoped if e.profile == p]) for p in sorted({e.profile for e in scoped if e.profile})]
    rows.append(row(None, scoped))
    return measured, rows


def write_link_list(collect_dir: Path, entries: Sequence[LinkListEntry]) -> None:
    """``collect/link_list.jsonl``: one line per entry, in file order."""
    path = Path(collect_dir) / LINK_LIST_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(e.as_dict(), sort_keys=True, ensure_ascii=False) + "\n" for e in entries)
    path.write_text(text, encoding="utf-8", newline="\n")


def source_rows(rows: Sequence[Recall]) -> list[dict[str, Any]]:
    """Rows for ``set_link_list_recall``, one per profile."""
    return [{"key": r.profile, "in_scope": r.in_scope, "found": r.found, "seen_not_kept": r.seen_not_kept,
             "not_found": r.not_found, "recall": r.recall} for r in rows if r.profile is not None]


def run_props(path: Path, entries: Sequence[LinkListEntry], rows: Sequence[Recall]) -> dict[str, Any]:
    """The overall link-list figures for the Run node."""
    overall = next(r for r in rows if r.profile is None)
    return {"linklist_name": Path(path).name, "linklist_in_scope": overall.in_scope,
            "linklist_found": overall.found,
            "linklist_out_of_scope": sum(e.outcome == "out_of_scope" for e in entries),
            "linklist_invalid": sum(e.outcome == "invalid" for e in entries)}


__all__ = ["FOUND_BY", "LINK_LIST_FILE", "LinkListEntry", "Recall", "measure_recall", "profile_for_url",
           "read_link_list", "run_props", "source_rows", "write_link_list"]
