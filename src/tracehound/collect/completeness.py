"""The per-source completeness record (Requirements 4.5, 4.6, 12.1-12.8).

One ``Completeness`` value per source profile and generation counts what
collection did with every listed entry: left out by the window, the listing
prefilter, the page cap or as already known; attempted; unreadable, with the
reason; outside the window after extraction; not relevant; a copy; read in
full or in part. ``check`` enforces the funnel identities, so no entry goes
uncounted.

The run folder keeps one record per generation and profile in
``collect/completeness.json``. The graph keeps cumulative counts on each
``Source`` node: each write adds the change from the record previously stored
for the same generation and profile, so running collect again for the same
generation leaves the graph's counts unchanged.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tracehound.collect.records import MethodReport

# Integer counts stored on Source nodes, added across generations.
COUNT_FIELDS: tuple[str, ...] = (
    "listed", "skipped_window", "skipped_window_after_extraction", "skipped_prefilter", "skipped_cap",
    "skipped_known", "attempted", "unreadable_total", "extracted", "not_relevant", "copies", "undated",
    "estimated_dates", "read_full", "read_partial", "read_archived", "archive_missed",
)

COMPLETENESS_FILE = "completeness.json"


@dataclass
class Completeness:
    """What collection did with one source's listed entries in one generation (Requirements 12.1-12.8).

    ``skipped_window`` counts entries outside the window both before fetching
    and after extraction; ``skipped_window_after_extraction`` is the second
    part. ``extracted`` counts attempted candidates that were read into a
    document.
    """

    source: str
    listed: int = 0
    skipped_window: int = 0
    skipped_window_after_extraction: int = 0
    skipped_prefilter: int = 0
    skipped_cap: int = 0
    skipped_known: int = 0
    attempted: int = 0
    unreadable: dict[str, int] = field(default_factory=dict)
    extracted: int = 0
    not_relevant: int = 0
    copies: int = 0
    undated: int = 0
    estimated_dates: int = 0
    read_full: int = 0
    read_partial: int = 0
    read_archived: int = 0
    archive_missed: int = 0
    found_by: dict[str, int] = field(default_factory=dict)
    methods: list[MethodReport] = field(default_factory=list)
    access_status: str | None = None
    access_note: str | None = None
    archive_fallback: bool = False

    @property
    def skipped_window_before(self) -> int:
        """Entries left out by the window before any fetch."""
        return self.skipped_window - self.skipped_window_after_extraction

    @property
    def unreadable_total(self) -> int:
        return sum(self.unreadable.values())

    def check(self) -> None:
        """Raise ``AssertionError`` naming the first funnel identity that does not hold (Requirement 12.2)."""
        identities = (
            ("listed == skipped_window_before + skipped_prefilter + skipped_cap + skipped_known + attempted",
             self.listed, self.skipped_window_before + self.skipped_prefilter + self.skipped_cap
             + self.skipped_known + self.attempted),
            ("attempted == sum(unreadable) + extracted", self.attempted, self.unreadable_total + self.extracted),
            ("extracted == skipped_window_after_extraction + not_relevant + copies + read_full + read_partial",
             self.extracted, self.skipped_window_after_extraction + self.not_relevant + self.copies
             + self.read_full + self.read_partial),
        )
        for name, left, right in identities:
            if left != right:
                raise AssertionError(f"completeness of source {self.source!r}: {name} does not hold "
                                     f"({left} != {right})")
        if self.read_archived > self.read_full + self.read_partial:
            raise AssertionError(f"completeness of source {self.source!r}: read_archived <= read_full + "
                                 f"read_partial does not hold ({self.read_archived} > "
                                 f"{self.read_full + self.read_partial})")
        if min(self.counts().values(), default=0) < 0 or any(v < 0 for v in self.unreadable.values()):
            raise AssertionError(f"completeness of source {self.source!r}: counts must not be negative")

    def counts(self) -> dict[str, int]:
        """The integer counts stored on the Source node."""
        return {name: int(getattr(self, name)) for name in COUNT_FIELDS}

    def as_dict(self) -> dict[str, Any]:
        data = dataclasses.asdict(self)
        data["unreadable"] = dict(sorted(self.unreadable.items()))
        data["found_by"] = dict(sorted(self.found_by.items()))
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Completeness:
        names = {f.name for f in dataclasses.fields(cls)}
        values = {k: v for k, v in data.items() if k in names}
        values["methods"] = [MethodReport(**m) for m in data.get("methods", [])]
        values["unreadable"] = {str(k): int(v) for k, v in (data.get("unreadable") or {}).items()}
        values["found_by"] = {str(k): int(v) for k, v in (data.get("found_by") or {}).items()}
        return cls(**values)


def method_dict(method: Any) -> dict[str, Any]:
    """A discovery method report as a plain dict, from a ``MethodReport`` or any value with its fields."""
    return {"method": str(method.method), "listings_tried": int(method.listings_tried),
            "listings_failed": int(method.listings_failed), "entries_seen": int(method.entries_seen),
            "candidates_added": int(method.candidates_added), "notes": [str(n) for n in method.notes]}


Records = dict[int, dict[str, Completeness]]


def load_records(collect_dir: Path) -> Records:
    """Per-generation records from ``collect/completeness.json``; empty when the file is absent."""
    path = Path(collect_dir) / COMPLETENESS_FILE
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {int(g): {k: Completeness.from_dict(v) for k, v in by_source.items()}
            for g, by_source in data.items()}


def save_records(collect_dir: Path, records: Records) -> None:
    path = Path(collect_dir) / COMPLETENESS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {str(g): {k: records[g][k].as_dict() for k in sorted(records[g])} for g in sorted(records)}
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def merge_records(records: Records, generation: int, new: Mapping[str, Completeness]) -> Records:
    """``records`` with this generation's records for the sources in ``new`` replaced."""
    merged = {g: dict(by_source) for g, by_source in records.items()}
    merged.setdefault(generation, {}).update(new)
    return merged


def _sum_maps(records: Records, key: str, attr: str) -> dict[str, int]:
    total: dict[str, int] = {}
    for g in sorted(records):
        rec = records[g].get(key)
        if rec is not None:
            for name, n in getattr(rec, attr).items():
                total[name] = total.get(name, 0) + n
    return dict(sorted(total.items()))


def graph_rows(records: Records, generation: int, new: Mapping[str, Completeness]) -> list[dict[str, Any]]:
    """Rows for ``set_completeness``: per source, the count changes from the record stored before for
    this generation (zero when none), and the cumulative unreadable reasons and found-by counts as JSON."""
    merged = merge_records(records, generation, new)
    rows: list[dict[str, Any]] = []
    for key in sorted(new):
        rec = new[key]
        old = records.get(generation, {}).get(key)
        old_counts = old.counts() if old is not None else dict.fromkeys(COUNT_FIELDS, 0)
        row: dict[str, Any] = {"key": key}
        row.update({name: value - old_counts[name] for name, value in rec.counts().items()})
        row["unreadable_reasons"] = json.dumps(_sum_maps(merged, key, "unreadable"), sort_keys=True)
        row["found_by_counts"] = json.dumps(_sum_maps(merged, key, "found_by"), sort_keys=True)
        row["discovery"] = json.dumps([method_dict(m) for m in rec.methods], sort_keys=True)
        row["access_status"] = rec.access_status
        row["access_note"] = rec.access_note
        row["archive_fallback"] = bool(rec.archive_fallback)
        rows.append(row)
    return rows


__all__ = ["COMPLETENESS_FILE", "COUNT_FIELDS", "Completeness", "graph_rows", "load_records", "merge_records",
           "method_dict", "save_records"]
