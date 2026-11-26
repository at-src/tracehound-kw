"""PageRank over the citation graph, its sensitivity variants and the ``rank`` subcommand (Requirements 4.14,
19.1-19.9, 45.1-45.6).

PageRank is computed inside the graph with saved queries, one iteration per
round trip. The members are every counted Document plus every Document or
Source a counted Document cites. Edges are the CITES pairs between members,
without self-loops; a weighted variant weights a pair by the summed ``count``
of all CITES edges between the two members, an unweighted variant gives every
pair weight 1. The rank of members with no outgoing pair (dangling members) is
spread evenly over all members, so scores sum to 1.

Four variants run: ``main`` (damping 0.85, weighted) writes ``pagerank``;
``d50`` (0.5), ``d95`` (0.95) and ``unweighted`` (0.85, every pair weight 1)
write ``pagerank_<name>``. Each other variant is compared with ``main`` by the
Spearman rank correlation of source totals and of document scores.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.graph.interface import GraphStore

DEFAULT_DAMPING = 0.85
DEFAULT_ITERATIONS = 100
DEFAULT_TOLERANCE = 1e-10
TOP_SOURCES = 10
# Relate refuses LIMIT null, so "no limit" is passed as a large integer.
NO_LIMIT = 1_000_000_000
LEVELS = ("sources", "documents")


@dataclass(frozen=True)
class PageRankResult:
    """How one PageRank computation ended."""

    iterations: int
    converged: bool
    final_delta: float
    node_count: int


@dataclass(frozen=True)
class PageRankVariant:
    """One PageRank setting: its name, damping factor and whether pairs are weighted by citation count."""

    name: str
    damping: float
    weighted: bool


VARIANTS: tuple[PageRankVariant, ...] = (
    PageRankVariant("main", 0.85, True),
    PageRankVariant("d50", 0.5, True),
    PageRankVariant("d95", 0.95, True),
    PageRankVariant("unweighted", 0.85, False),
)


@dataclass(frozen=True)
class RankAgreement:
    """Spearman rank correlation between one variant and ``main`` at one level (Requirement 45.2)."""

    variant: str
    level: str          # "sources" or "documents"
    n: int
    spearman: float | None


def pagerank(store: GraphStore, *, damping: float = DEFAULT_DAMPING, weighted: bool = True,
             variant: str = "main", max_iterations: int = DEFAULT_ITERATIONS,
             tolerance: float = DEFAULT_TOLERANCE) -> PageRankResult:
    """Compute one PageRank variant in the graph and write it to its score property (Requirements 19.1-19.5).

    Iterates until the L1 change between rounds falls below ``tolerance`` or
    ``max_iterations`` rounds have run. Nodes outside the member set end with
    no score property for the variant.
    """
    store.run("pagerank_reset")
    store.run("pagerank_members")
    rows = store.run("pagerank_init", {"weighted": weighted})
    n = int(rows[0]["n"]) if rows else 0
    if n == 0:
        store.run("pagerank_finish", {"variant": variant})
        return PageRankResult(0, True, 0.0, 0)
    iterations = 0
    delta = math.inf
    while iterations < max_iterations and delta >= tolerance:
        dangling = float(store.read("pagerank_dangling")[0]["dangling"] or 0.0)
        store.run("pagerank_step", {"damping": damping, "n": n, "dangling": dangling, "weighted": weighted})
        delta = float(store.run("pagerank_commit")[0]["delta"])
        iterations += 1
    store.run("pagerank_finish", {"variant": variant})
    return PageRankResult(iterations, delta < tolerance, delta if iterations else 0.0, n)


def _average_ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        mean = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = mean
        i = j + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Spearman rank correlation: Pearson correlation of average ranks, ties sharing their mean rank.

    ``None`` when there are fewer than three pairs or either side has a single
    distinct value (Requirement 45.2).
    """
    if len(xs) != len(ys):
        raise ValueError("spearman needs two sequences of the same length")
    if len(xs) < 3 or len(set(xs)) < 2 or len(set(ys)) < 2:
        return None
    rx, ry = _average_ranks(xs), _average_ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    return max(-1.0, min(1.0, cov / math.sqrt(vx * vy)))


def _agreement(store: GraphStore) -> list[RankAgreement]:
    sources = store.read("source_ranking", {"limit": NO_LIMIT})
    documents = [r for r in store.read("pagerank_scores", {"limit": NO_LIMIT}) if r["label"] == "Document"]
    out: list[RankAgreement] = []
    for v in VARIANTS[1:]:
        xs = [float(r["total"]) for r in sources]
        ys = [float(r[f"total_{v.name}"]) for r in sources]
        out.append(RankAgreement(v.name, "sources", len(xs), spearman(xs, ys)))
        pairs = [(r["pagerank"], r[f"pagerank_{v.name}"]) for r in documents
                 if r["pagerank"] is not None and r[f"pagerank_{v.name}"] is not None]
        out.append(RankAgreement(v.name, "documents", len(pairs),
                                 spearman([float(a) for a, _ in pairs], [float(b) for _, b in pairs])))
    return out


def _warning(name: str, result: PageRankResult) -> str:
    return (f"PageRank variant {name} did not converge after {result.iterations} iterations "
            f"(final L1 change {result.final_delta:.3g})")


def pagerank_all(store: GraphStore, **kwargs: Any) -> tuple[dict[str, PageRankResult], list[RankAgreement], list[str]]:
    """Run every variant in ``VARIANTS`` order, compare each with ``main`` and record both on the latest Run node.

    ``kwargs`` (``max_iterations``, ``tolerance``) go to every ``pagerank`` call.
    Returns the results by variant, the rank agreement list and a warning for
    each variant other than ``main`` that did not converge (Requirements
    19.6-19.9, 45.1-45.6).
    """
    results = {v.name: pagerank(store, damping=v.damping, weighted=v.weighted, variant=v.name, **kwargs)
               for v in VARIANTS}
    agreement = _agreement(store)
    warnings = [_warning(v.name, results[v.name]) for v in VARIANTS[1:] if not results[v.name].converged]
    runs = store.read("run_info")
    if runs:
        main = results["main"]
        variants = {v.name: {"damping": v.damping, "weighted": v.weighted, "iterations": results[v.name].iterations,
                             "converged": results[v.name].converged, "final_delta": results[v.name].final_delta}
                    for v in VARIANTS}
        store.run("upsert_run", {"id": runs[0]["id"], "props": {
            "pagerank_iterations": main.iterations,
            "pagerank_converged": main.converged,
            "pagerank_final_delta": main.final_delta,
            "pagerank_variants": json.dumps(variants, sort_keys=True),
            "pagerank_agreement": json.dumps([asdict(a) for a in agreement], sort_keys=True),
        }})
    return results, agreement, warnings


def rank(store: GraphStore, *, max_iterations: int = DEFAULT_ITERATIONS,
         tolerance: float = DEFAULT_TOLERANCE) -> tuple[dict[str, Any], list[str]]:
    """The ``rank`` stage: every variant, the agreement and the top sources; returns (result, warnings)."""
    results, agreement, warnings = pagerank_all(store, max_iterations=max_iterations, tolerance=tolerance)
    if not results["main"].converged:
        warnings.insert(0, _warning("main", results["main"]))
    result = {
        "variants": {name: {"iterations": r.iterations, "converged": r.converged, "final_delta": r.final_delta}
                     for name, r in results.items()},
        "node_count": results["main"].node_count,
        "agreement": [asdict(a) for a in agreement],
        "top_sources": store.read("source_ranking", {"limit": TOP_SOURCES}),
    }
    return result, warnings


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _positive_float(text: str) -> float:
    value = float(text)
    if not value > 0 or math.isinf(value):
        raise argparse.ArgumentTypeError("must be a positive number")
    return value


def _rank_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound rank <run>`` (Requirements 4.14, 19.1-19.9, 45.1-45.6)."""
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.config import load_run_config  # noqa: PLC0415
    from tracehound.runs import CONFIG_NAME, StageOutcome, check_run_name, read_manifest, run_stage  # noqa: PLC0415

    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    config = load_run_config(run_dir / CONFIG_NAME)
    adapter = get_adapter(config.adapter)

    def body(sctx: Any) -> Any:
        result, warnings = rank(sctx.store, max_iterations=args.iterations, tolerance=args.tolerance)
        return StageOutcome(result=result, warnings=warnings)

    outcome = run_stage("rank", run_dir, adapter, body)
    if outcome.text is None and "variants" in outcome.result:
        r = outcome.result
        main = r["variants"]["main"]
        state = "converged" if main["converged"] else "did not converge"
        top = ", ".join(f"{s['key']} {s['total']:.4f}" for s in r["top_sources"][:3]) or "none"
        outcome.text = (f"rank: {r['node_count']} nodes, main PageRank {state} after {main['iterations']} "
                        f"iterations; top sources: {top}")
    return outcome


def _configure_rank(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--iterations", type=_positive_int, default=DEFAULT_ITERATIONS,
                        help=f"most PageRank iterations per variant (default {DEFAULT_ITERATIONS})")
    parser.add_argument("--tolerance", type=_positive_float, default=DEFAULT_TOLERANCE,
                        help=f"L1 change below which PageRank stops (default {DEFAULT_TOLERANCE:g})")


register(Command(name="rank", help="compute PageRank over the citation graph and rank sources",
                 configure=_configure_rank, handler=_rank_handler))


__all__ = ["DEFAULT_DAMPING", "DEFAULT_ITERATIONS", "DEFAULT_TOLERANCE", "NO_LIMIT", "VARIANTS", "PageRankResult",
           "PageRankVariant", "RankAgreement", "pagerank", "pagerank_all", "rank", "spearman"]
