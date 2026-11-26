"""Review samples for the language rules and their scoring (Requirements 44.1-44.7).

``language --sample N`` writes ``review/sample-main.csv`` (``--holdout``:
``review/sample-holdout.csv``) for a person to mark. Each rule family has a
population of units:

- ``framing:hedged``, ``framing:denied``, ``framing:label``: carrying sentences
  (a subject sentence that carries a claim, one unit per sentence and claim);
  the rule fired when the sentence's framing is that family's framing;
- ``loaded_words``: the headline and subject sentences of counted documents;
  fired when the sentence holds a loaded word;
- ``unnamed_sources``: counted documents; fired when the text holds an
  unnamed-source phrase.

Per family, N items are drawn without replacement: ``floor(N/2)`` from the
units where the rule did not fire (miss candidates) and the rest from the units
where it fired (hits), or all of them when there are fewer. Each draw is seeded
by the run name, the family, the sample kind and hit or miss, so the same graph
and arguments give a byte-identical file. Item ids carry the family, so no item
appears twice. The holdout sample needs the main sample and leaves out every
item id in it. Once a holdout sample exists, the main sample is not drawn
again.

``language --review CSV`` reads a marked file. Its sample kind is found from
its item ids and must match the kind ``review/samples.json`` records for the
file's name, when it records that name. Hit rows are marked
``correct`` or ``incorrect``, miss rows ``should_match`` or
``should_not_match``; rows with an empty mark are ignored. Per family,
precision is correct over marked hits, and recall is estimated as
``pH / (pH + mN)`` with p the precision, m the share of marked misses that
should have matched, H the hits and N the non-hits in the population; it is
``None`` when either sample has no marked rows or the denominator is 0. The
scores are stored on the latest Run node as ``language_quality`` (JSON text
``{family: {main: {...}, holdout: {...}}}``), replacing only the same kind.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tracehound.cli import CommandResult
from tracehound.errors import UsageError

FAMILIES = ("framing:hedged", "framing:denied", "framing:label", "loaded_words", "unnamed_sources")
COLUMNS = ("item_id", "family", "fired", "text", "mark")
REVIEW_DIR = "review"
SAMPLES_FILE = "samples.json"
KINDS = ("main", "holdout")
TEXT_CHARS = 400
HIT_MARKS = ("correct", "incorrect")
MISS_MARKS = ("should_match", "should_not_match")


@dataclass(frozen=True)
class Unit:
    """One reviewable unit: where a rule fired (a hit) or did not (a miss candidate)."""

    item_id: str
    family: str
    fired: bool
    text: str


def sample_file(kind: str) -> str:
    return f"sample-{kind}.csv"


def _clip(text: str) -> str:
    return " ".join(str(text).split())[:TEXT_CHARS]


# ---------------------------------------------------------------------------
# Populations
# ---------------------------------------------------------------------------


def populations(store: Any, run_dir: Path, config: Any) -> dict[str, list[Unit]]:
    """Every family's units, sorted by item id."""
    from tracehound.analyse import language  # noqa: PLC0415

    lex = language.load_lexicons(config.language.loaded_words)
    patterns = config.subject.patterns()
    docs = {d.id: d for d in language.counted_documents(store, run_dir)}
    out: dict[str, list[Unit]] = {f: [] for f in FAMILIES}
    for carrier in store.read("claim_carriers"):
        doc = docs.get(str(carrier["doc_id"]))
        if doc is None:
            continue
        for index, framing in language.carrying_framings(carrier, doc, lex, patterns):
            for family in FAMILIES[:3]:
                out[family].append(Unit(f"{family}:{doc.id}:{index}:{carrier['claim']}", family,
                                        framing == family.split(":", 1)[1], _clip(doc.sentences[index])))
    for doc in docs.values():
        for index in language.subject_indexes(doc, patterns):
            sentence = doc.sentences[index]
            out["loaded_words"].append(Unit(f"loaded_words:{doc.id}:{index}", "loaded_words",
                                            bool(language.loaded_in_sentence(sentence, lex)), _clip(sentence)))
        text = doc.text or ""
        matches = language.unnamed_matches(text, lex)
        shown = text[max(0, matches[0].start() - TEXT_CHARS // 3):] if matches else text
        out["unnamed_sources"].append(Unit(f"unnamed_sources:{doc.id}", "unnamed_sources", bool(matches),
                                           _clip(shown)))
    return {f: sorted(units, key=lambda u: u.item_id) for f, units in out.items()}


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------


def _seeded(run: str, family: str, kind: str, side: str) -> random.Random:
    return random.Random(hashlib.sha256(f"{run}\n{family}\n{kind}\n{side}".encode()).hexdigest())


def draw(units: Sequence[Unit], share: int, run: str, family: str, kind: str,
         exclude: frozenset[str] = frozenset()) -> list[Unit]:
    """``floor(share/2)`` miss candidates and ``share - floor(share/2)`` hits (or all when fewer), without
    replacement, leaving out ``exclude`` (Requirements 44.1-44.3)."""
    pool = [u for u in units if u.item_id not in exclude]
    hits = [u for u in pool if u.fired]
    misses = [u for u in pool if not u.fired]
    n_miss = min(share // 2, len(misses))
    n_hit = min(share - share // 2, len(hits))
    picked = _seeded(run, family, kind, "hit").sample(hits, n_hit)
    picked += _seeded(run, family, kind, "miss").sample(misses, n_miss)
    return sorted(picked, key=lambda u: (not u.fired, u.item_id))


def build_sample(pops: Mapping[str, Sequence[Unit]], share: int, run: str, kind: str,
                 exclude: frozenset[str] = frozenset()) -> list[Unit]:
    """The sample of every family, in family order."""
    return [u for family in FAMILIES for u in draw(pops.get(family, ()), share, run, family, kind, exclude)]


def sample_csv(units: Sequence[Unit]) -> str:
    """The sample as CSV text with ``\\n`` line ends and an empty mark column."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    for u in units:
        writer.writerow([u.item_id, u.family, "yes" if u.fired else "no", u.text, ""])
    return buffer.getvalue()


def _read_samples(review_dir: Path) -> dict[str, Any]:
    path = review_dir / SAMPLES_FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _open_graph(run_dir: Path, *, read_only: bool) -> Any:
    from tracehound.graph.interface import open_store  # noqa: PLC0415
    from tracehound.runs import graph_path  # noqa: PLC0415

    if not graph_path(run_dir).is_file():
        raise UsageError(f"run {run_dir.name!r} has no graph file; run init first", code="usage.run", field="run")
    return open_store(graph_path(run_dir), read_only=read_only)


def _latest_run(store: Any, run_dir: Path) -> dict[str, Any]:
    rows = store.read("run_info")
    if not rows:
        raise UsageError(f"run {run_dir.name!r} has no Run node; run init first", code="usage.run", field="run")
    run = rows[0]
    if "language" not in list(run.get("analyses_ran") or []):
        raise UsageError(f"run {run_dir.name!r} has no language results; run language first",
                         code="usage.stage_order", field="language")
    return run


def sample_command(run_dir: Path, config: Any, share: int, *, holdout: bool = False) -> CommandResult:
    """``language --sample N [--holdout]``: write the sample file and record its items (Requirements
    44.1-44.4)."""
    kind = "holdout" if holdout else "main"
    review_dir = run_dir / REVIEW_DIR
    samples = _read_samples(review_dir)
    exclude: frozenset[str] = frozenset()
    if not holdout and (isinstance(samples.get("holdout"), dict)
                        or (review_dir / sample_file("holdout")).is_file()):
        raise UsageError(f"a held-out sample already exists; remove {REVIEW_DIR}/ to start again",
                         code="usage.review", field="sample")
    if holdout:
        main = samples.get("main")
        if not isinstance(main, dict) or not (review_dir / sample_file("main")).is_file():
            raise UsageError(f"the holdout sample needs the main sample {REVIEW_DIR}/{sample_file('main')}; "
                             "run language --sample N first", code="usage.review", field="holdout")
        exclude = frozenset(main.get("items", {}))
    store = _open_graph(run_dir, read_only=True)
    try:
        run = _latest_run(store, run_dir)
        units = build_sample(populations(store, run_dir, config), share, run_dir.name, kind, exclude)
    finally:
        store.close()
    review_dir.mkdir(parents=True, exist_ok=True)
    target = review_dir / sample_file(kind)
    target.write_bytes(sample_csv(units).encode("utf-8"))
    samples[kind] = {"file": sample_file(kind), "n": share,
                     "items": {u.item_id: [u.family, "yes" if u.fired else "no"] for u in units}}
    (review_dir / SAMPLES_FILE).write_text(json.dumps(samples, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    per_family = {f: sum(1 for u in units if u.family == f) for f in FAMILIES}
    result = {"kind": kind, "file": target.relative_to(run_dir).as_posix(), "n": share, "items": len(units),
              "per_family": per_family}
    return CommandResult(result=result, run=run_dir.name, generation=int(run["generation"]),
                         text=f"language: wrote {len(units)} items to {result['file']}")


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def recall_estimate(precision: float | None, miss_share: float | None, hits: int, non_hits: int) -> float | None:
    """``pH / (pH + mN)``, or ``None`` when ``p`` or ``m`` is unknown or the denominator is 0 (Requirement
    44.6)."""
    if precision is None or miss_share is None:
        return None
    denominator = precision * hits + miss_share * non_hits
    return None if denominator == 0 else precision * hits / denominator


def score_family(marks: Sequence[tuple[bool, str]], hits: int, non_hits: int) -> dict[str, Any]:
    """Precision and estimated recall from ``(fired, mark)`` pairs of one family (Requirements 44.5, 44.6)."""
    hit_marks = [m for fired, m in marks if fired]
    miss_marks = [m for fired, m in marks if not fired]
    precision = hit_marks.count("correct") / len(hit_marks) if hit_marks else None
    miss_share = miss_marks.count("should_match") / len(miss_marks) if miss_marks else None
    return {"marked_hits": len(hit_marks), "correct": hit_marks.count("correct"),
            "marked_misses": len(miss_marks), "should_match": miss_marks.count("should_match"),
            "population_hits": hits, "population_non_hits": non_hits,
            "precision": precision, "recall": recall_estimate(precision, miss_share, hits, non_hits)}


def _not_from_sample(path: Path, why: str) -> UsageError:
    return UsageError(f"{path}: not a review sample written by language --sample ({why})", code="usage.review",
                      field="review")


def read_marks(path: Path, samples: Mapping[str, Any]) -> tuple[str, list[tuple[str, bool, str]]]:
    """The sample kind and the marked ``(family, fired, mark)`` rows of a reviewed file; raises ``UsageError``
    naming the file or row for any problem (Requirement 44.7)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise UsageError(f"{path}: cannot be read: {exc}", code="usage.review", field="review") from None
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or tuple(rows[0]) != COLUMNS:
        raise _not_from_sample(path, "the header is not " + ",".join(COLUMNS))
    body = rows[1:]
    kind = next((k for k in KINDS if isinstance(samples.get(k), dict)
                 and any(r and r[0] in samples[k].get("items", {}) for r in body)), None)
    if kind is None:
        raise _not_from_sample(path, "no item id belongs to a recorded sample")
    named = next((k for k in KINDS if isinstance(samples.get(k), dict) and samples[k].get("file") == path.name),
                 None)
    if named is not None and named != kind:
        raise UsageError(f"{path}: its item ids belong to the {kind} sample, but {REVIEW_DIR}/{SAMPLES_FILE} "
                         f"records {path.name} as the {named} sample", code="usage.review", field="review")
    items = samples[kind]["items"]
    out = []
    for number, row in enumerate(body, start=2):
        where = f"{path}: row {number}"
        if len(row) != len(COLUMNS):
            raise UsageError(f"{where}: expected {len(COLUMNS)} columns", code="usage.review", field="review")
        item_id, family, fired, _, mark = row
        if item_id not in items:
            raise UsageError(f"{where}: unknown item id {item_id!r}", code="usage.review", field="review")
        if [family, fired] != list(items[item_id]):
            raise UsageError(f"{where}: family or fired differs from the written sample", code="usage.review",
                             field="review")
        mark = mark.strip().lower()
        if not mark:
            continue
        allowed = HIT_MARKS if fired == "yes" else MISS_MARKS
        if mark not in allowed:
            raise UsageError(f"{where}: mark {mark!r} must be one of {', '.join(allowed)} or empty",
                             code="usage.review", field="review")
        out.append((family, fired == "yes", mark))
    return kind, out


def review_command(run_dir: Path, config: Any, path: Path) -> CommandResult:
    """``language --review CSV``: score the marks and store them on the latest Run node (Requirements
    44.5-44.7). Nothing changes when the file is refused."""
    samples = _read_samples(run_dir / REVIEW_DIR)
    if not path.is_file():
        raise UsageError(f"{path}: no such file", code="usage.review", field="review")
    kind, marks = read_marks(path, samples)
    store = _open_graph(run_dir, read_only=False)
    try:
        run = _latest_run(store, run_dir)
        pops = populations(store, run_dir, config)
        try:
            quality = json.loads(run.get("language_quality") or "{}")
        except (TypeError, json.JSONDecodeError):
            quality = {}
        if not isinstance(quality, dict):
            quality = {}
        scored: dict[str, Any] = {}
        for family in FAMILIES:
            units = pops.get(family, [])
            hits = sum(1 for u in units if u.fired)
            scored[family] = score_family([(f, m) for fam, f, m in marks if fam == family], hits,
                                          len(units) - hits)
            entry = quality.get(family) if isinstance(quality.get(family), dict) else {}
            quality[family] = {**entry, kind: scored[family]}
        store.run("upsert_run", {"id": run["id"],
                                 "props": {"language_quality": json.dumps(quality, sort_keys=True)}})
    finally:
        store.close()
    result = {"kind": kind, "file": str(path), "marked": len(marks), "families": scored}
    return CommandResult(result=result, run=run_dir.name, generation=int(run["generation"]),
                         text=f"language: scored {len(marks)} marked rows of the {kind} sample")


__all__ = ["COLUMNS", "FAMILIES", "Unit", "build_sample", "draw", "populations", "read_marks", "recall_estimate",
           "review_command", "sample_command", "sample_csv", "score_family"]
