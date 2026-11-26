"""``tracehound compare``: finished runs side by side (Algorithm A19, Requirements 1.18, 47.1-47.8).

Every run's graph is opened read-only and the same saved queries run on each:
``compare_totals``, ``compare_sources``, ``compare_daily``, ``tone_by_source``,
``claim_framing`` and ``loaded_words``. The comparison computes no figure of
its own: it aligns the rows by day offset, marks tone, framing and loaded-word
figures as not comparable when the rubric hashes differ, lists the caveats and
lists every cell whose base is below ``--min-n`` as anecdotal. Output goes to
``<runs-dir>/compare/<run-a>+<run-b>[+...]/`` or ``--out``, never inside a run
folder. The wording states how figures differ, never why.
"""

from __future__ import annotations

import argparse
import datetime
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import UsageError
from tracehound.graph.interface import open_store
from tracehound.runs import check_run_name, current_generation, graph_path, manifest_path

ALL_ROWS = 1_000_000_000
COMPARE_DIR = "compare"
FAMILIES = ("tone", "framing", "loaded_words")


@dataclass(frozen=True)
class RunFigures:
    run: str
    adapter: str
    window: tuple[str, str]
    event_date: str | None
    totals: dict
    sources: list[dict]
    daily: list[dict]
    tone: list[dict]
    framing: list[dict]
    loaded_words: list[dict]
    rubric: dict


@dataclass(frozen=True)
class Comparison:
    runs: list[RunFigures]
    align: str
    min_n: int
    comparable: dict[str, bool]
    caveats: list[dict]
    small_cells: list[dict]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def default_out(runs_dir: Path, names: list[str]) -> Path:
    return Path(runs_dir) / COMPARE_DIR / "+".join(sorted(names))


def _day(value: Any) -> datetime.date:
    return datetime.date.fromisoformat(str(value)[:10])


def _rubric(totals: dict) -> dict:
    lexicon = totals.get("lexicon_sha256")
    return {"tone": totals.get("tone_prompt_sha256"), "framing": lexicon, "loaded_words": lexicon,
            "tracehound_version": totals.get("tracehound_version")}


def _figures(run_dir: Path, align: str) -> RunFigures:
    if not graph_path(run_dir).is_file() or not manifest_path(run_dir).is_file():
        raise UsageError(f"run {run_dir.name!r} does not exist", code="usage.run", field="run")
    if not current_generation(run_dir).finished:
        raise UsageError(f"run {run_dir.name!r} has no finished generation", code="usage.generation", field="run")
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        totals = store.read("compare_totals")[0]
        sources = store.read("compare_sources")
        daily = store.read("compare_daily")
        tone = store.read("tone_by_source", {"limit": ALL_ROWS})
        framing = store.read("claim_framing", {"limit": ALL_ROWS})
        loaded = store.read("loaded_words", {"limit": ALL_ROWS})
    finally:
        store.close()
    if align == "event" and not totals.get("event_date"):
        raise UsageError(f"run {run_dir.name!r} has no event date; use --align window", code="usage.arguments",
                         field="align")
    start = _day(totals["event_date"] if align == "event" else totals["window_start"])
    daily = sorted(({**d, "offset": (_day(d["date"]) - start).days} for d in daily),
                   key=lambda d: (d["offset"], str(d["date"])))
    return RunFigures(run=run_dir.name, adapter=str(totals.get("adapter")),
                      window=(str(totals.get("window_start")), str(totals.get("window_end"))),
                      event_date=totals.get("event_date"), totals=totals, sources=sources, daily=daily,
                      tone=tone, framing=framing, loaded_words=loaded, rubric=_rubric(totals))


def _caveats(figures: list[RunFigures]) -> list[dict]:
    names = [f.run for f in figures]
    keys = [{s["key"] for s in f.sources} for f in figures]
    partial = sorted(set().union(*keys) - set.intersection(*keys))
    caveats = []
    if partial:
        caveats.append({"code": "sources_not_in_every_run", "runs": names, "sources": partial,
                        "message": f"{len(partial)} sources appear in some of the runs but not in every one"})
    for f in figures:
        t = f.totals
        days = (_day(f.window[1]) - _day(f.window[0])).days + 1
        caveats.append({"code": "read_in_full", "runs": [f.run], "count": t["read_full"], "base": t["documents"],
                        "message": f"{f.run}: {t['read_full']} of {t['documents']} documents were read in full"})
        caveats.append({"code": "window_days", "runs": [f.run], "days": days,
                        "message": f"{f.run}: the window covers {days} days"})
        caveats.append({"code": "estimated_dates", "runs": [f.run], "count": t["estimated"], "base": t["documents"],
                        "message": f"{f.run}: {t['estimated']} of {t['documents']} documents have estimated dates"})
    return caveats


def _small_cells(figures: list[RunFigures], min_n: int) -> list[dict]:
    cells = []
    for f in figures:
        for s in f.sources:
            if int(s["documents"]) < min_n:
                cells.append({"run": f.run, "figure": "documents", "source": s["key"], "base": int(s["documents"])})
        for s in f.tone:
            if int(s.get("rated") or 0) < min_n:
                cells.append({"run": f.run, "figure": "median_tone", "source": s["source"],
                              "base": int(s.get("rated") or 0)})
        for d in f.daily:
            if int(d["documents"]) < min_n:
                cells.append({"run": f.run, "figure": "daily_documents", "date": str(d["date"]),
                              "base": int(d["documents"])})
    return cells


def compare(run_dirs: list[Path], *, align: str = "window", min_n: int = 10) -> Comparison:
    if len(run_dirs) < 2:
        raise UsageError("compare needs at least two runs", code="usage.arguments", field="runs")
    if align not in ("window", "event"):
        raise UsageError(f"--align must be window or event, not {align!r}", code="usage.arguments", field="align")
    if not isinstance(min_n, int) or min_n < 1:
        raise UsageError("--min-n must be a whole number of 1 or more", code="usage.arguments", field="min_n")
    figures = [_figures(p, align) for p in sorted(run_dirs, key=lambda p: p.name)]
    if len({f.adapter for f in figures}) > 1:
        raise UsageError("the runs use different adapters: " + ", ".join(f"{f.run} {f.adapter}" for f in figures),
                         code="usage.arguments", field="runs")
    comparable = {fam: len({f.rubric[fam] for f in figures}) == 1 and all(f.rubric[fam] for f in figures)
                  for fam in FAMILIES}
    caveats = _caveats(figures)
    for fam in FAMILIES:
        if not comparable[fam]:
            caveats.append({"code": f"{fam}_not_comparable", "runs": [f.run for f in figures],
                            "message": f"{fam.replace('_', ' ')} figures are shown per run only: the runs do not "
                                       "share the same rubric, or one of them did not run it"})
    return Comparison(runs=figures, align=align, min_n=min_n, comparable=comparable, caveats=caveats,
                      small_cells=_small_cells(figures, min_n))


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Run comparison</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; style-src 'unsafe-inline'">
<style>body{font:15px/1.5 system-ui,sans-serif;margin:2rem auto;max-width:1100px;padding:0 1rem;color:#1d1d1f}
table{border-collapse:collapse;margin:.5rem 0 1.5rem}td,th{border-bottom:1px solid #ddd;padding:.25rem .6rem;text-align:left}
.anecdotal{color:#8a6d00}.note{color:#555}</style></head>
<body><h1>Run comparison</h1><div id="app"></div>
<script src="data.js"></script><script src="compare.js"></script></body></html>
"""

SCRIPT = r"""(function () {
  var data = window.TRACEHOUND_COMPARISON, app = document.getElementById('app');
  function el(tag, text, cls) { var e = document.createElement(tag); if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls; app.appendChild(e); return e; }
  function table(head, rows) { var t = document.createElement('table'), tr = t.insertRow();
    head.forEach(function (h) { var th = document.createElement('th'); th.textContent = h; tr.appendChild(th); });
    rows.forEach(function (r) { var row = t.insertRow(); r.forEach(function (c) {
      var td = row.insertCell(); td.textContent = c[0]; if (c[1]) td.className = c[1]; }); });
    app.appendChild(t); }
  var small = {}; data.small_cells.forEach(function (c) {
    small[[c.run, c.figure, c.source || c.date].join('|')] = true; });
  function mark(run, figure, key) { return small[[run, figure, key].join('|')] ? 'anecdotal' : ''; }
  el('p', 'Days are aligned by ' + (data.align === 'event' ? 'days since each run\'s event date' :
    'days since each run\'s window start') + '. Cells with a base below ' + data.min_n +
    ' are marked as anecdotal.', 'note');
  el('h2', 'Totals per run');
  table(['Run', 'Window', 'Documents', 'Read in full', 'Estimated dates', 'Sources'], data.runs.map(function (r) {
    var t = r.totals; return [[r.run], [r.window[0] + ' to ' + r.window[1]], [String(t.documents)],
      [t.read_full + ' of ' + t.documents], [t.estimated + ' of ' + t.documents], [String(t.sources)]]; }));
  el('h2', 'Documents per source');
  data.runs.forEach(function (r) { el('h3', r.run);
    table(['Source', 'Documents'], r.sources.map(function (s) {
      return [[s.name || s.key], [String(s.documents), mark(r.run, 'documents', s.key)]]; })); });
  el('h2', 'Documents per day');
  data.runs.forEach(function (r) { el('h3', r.run);
    table(['Day', 'Date', 'Documents'], r.daily.map(function (d) {
      return [[String(d.offset)], [d.date], [String(d.documents), mark(r.run, 'daily_documents', d.date)]]; })); });
  el('h2', 'Tone by source');
  if (!data.comparable.tone) el('p', 'Tone figures are not comparable between these runs and are shown per run only.', 'note');
  data.runs.forEach(function (r) { el('h3', r.run);
    table(['Source', 'Median tone', 'Rated'], r.tone.map(function (s) {
      return [[s.name || s.source], [s.median_tone === null ? 'none rated' : String(s.median_tone),
        mark(r.run, 'median_tone', s.source)], [s.rated + ' of ' + s.documents]]; })); });
  el('h2', 'Limits of this comparison');
  var ul = el('ul'); data.caveats.forEach(function (c) { var li = document.createElement('li');
    li.textContent = c.message; ul.appendChild(li); });
})();
"""


def write_comparison(comparison: Comparison, out: Path, *, page: bool) -> list[Path]:
    import json  # noqa: PLC0415

    from tracehound.report.build import js_json  # noqa: PLC0415

    out.mkdir(parents=True, exist_ok=True)
    data = comparison.as_dict()
    written = []

    def put(name: str, text: str) -> None:
        path = out / name
        tmp = path.with_name(name + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
        written.append(path)

    put("comparison.json", json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, default=str) + "\n")
    if page:
        put("data.js", f"window.TRACEHOUND_COMPARISON = {js_json(json.loads(json.dumps(data, default=str)))};\n")
        put("compare.js", SCRIPT)
        put("comparison.html", PAGE)
    return written


def _compare_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    runs_dir = Path(ctx.runs_dir)
    run_dirs = [runs_dir / check_run_name(name) for name in args.runs]
    if len(set(run_dirs)) != len(run_dirs):
        raise UsageError("a run is named more than once", code="usage.arguments", field="runs")
    out = Path(args.out) if args.out else default_out(runs_dir, list(args.runs))
    resolved = out.resolve()
    for run_dir in run_dirs:
        if resolved == run_dir.resolve() or run_dir.resolve() in resolved.parents:
            raise UsageError(f"--out {str(out)!r} is inside run {run_dir.name!r}; comparisons are never written "
                             "inside a run folder", code="usage.arguments", field="out")
    comparison = compare(run_dirs, align=args.align, min_n=args.min_n)
    written = write_comparison(comparison, out, page=args.page)
    result = comparison.as_dict() | {"out": out.as_posix(), "files": [p.name for p in written]}
    lines = [f"compared {', '.join(f.run for f in comparison.runs)} (days aligned by {comparison.align})"]
    lines += [f"  {f.run}: {f.totals['documents']} documents from {f.totals['sources']} sources" for f in comparison.runs]
    lines += [f"  limit: {c['message']}" for c in comparison.caveats]
    lines.append(f"  {len(comparison.small_cells)} cells have a base below {comparison.min_n} and are marked anecdotal")
    lines.append(f"written to {out.as_posix()}")
    return CommandResult(result=result, text="\n".join(lines))


def _configure_compare(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("runs", nargs="+", help="two or more finished run names")
    parser.add_argument("--align", default="window", help="align days by window start (window) or event date (event)")
    parser.add_argument("--min-n", type=int, default=10, metavar="N",
                        help="cells with a base below N are marked anecdotal (default 10)")
    parser.add_argument("--out", default=None, metavar="DIR", help="output folder (default <runs-dir>/compare/<runs>)")
    parser.add_argument("--page", action="store_true", default=False, help="also write comparison.html and data.js")


register(Command(name="compare", help="put two or more finished runs side by side with the limits stated",
                 configure=_configure_compare, handler=_compare_handler))

__all__ = ["Comparison", "RunFigures", "compare", "default_out", "write_comparison"]