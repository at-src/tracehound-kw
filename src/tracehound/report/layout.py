"""Layout of the source-level citation graph for the report (Requirements 28.5, 40.1-40.9).

``layout`` places the nodes with a seeded force-directed method, so the same
graph and seed give the same positions whatever order the nodes and edges
arrive in. ``build_graph_view`` reads the source-level edges and nodes through
saved queries (``citation_graph``, ``citation_graph_nodes`` and, when the
language analysis ran, ``unnamed_ties``) and returns the precomputed view
stored in ``report.json`` under ``graph_view``.
"""

from __future__ import annotations

import hashlib
import math
import random
from collections.abc import Iterable, Mapping
from typing import Any

from tracehound.analyse.stats import NO_LIMIT, run_node
from tracehound.graph.interface import GraphStore

WIDTH = 1000
HEIGHT = 700
ITERATIONS = 300

UNNAMED_ID = "unnamed"
SHAPES = {"in_corpus": "circle", "outside": "square", "primary": "diamond", "unnamed": "triangle"}
KIND_LABELS = {"in_corpus": "Source in the run", "outside": "Source outside the run",
               "primary": "Primary document", "unnamed": "Unnamed sources"}
# Colour-blind-safe palette (Okabe and Ito); regions beyond it reuse it in order.
PALETTE = ("#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000")
NO_REGION_COLOUR = "#999999"


def edge_width(documents: int) -> float:
    """The drawn width of an edge carrying ``documents`` citing documents: 1 + log2(1 + documents)
    (Requirement 40.3)."""
    return 1.0 + math.log2(1 + max(int(documents), 0))


def _rng(seed: str) -> random.Random:
    return random.Random(int.from_bytes(hashlib.sha256(seed.encode("utf-8")).digest(), "big"))


def layout(nodes: Iterable[str], edges: Iterable[tuple[str, str, int]], *, seed: str, width: float = WIDTH,
           height: float = HEIGHT, iterations: int = ITERATIONS) -> dict[str, tuple[float, float]]:
    """Positions ``{id: (x, y)}`` inside ``[0, width] x [0, height]``, rounded to one decimal (Requirement 40.1).

    ``edges`` are ``(from, to, documents)``. Starting points come from a
    ``random.Random`` seeded with the SHA-256 of ``seed``, drawn for the ids
    in sorted order. Each step applies repulsion over every sorted pair and
    attraction over the edges sorted by ``(from, to)``, weighted by
    ``log1p(documents)``; moves are capped by a temperature that cools
    linearly, and positions are clamped to the area after every step. Self
    edges and edges to unknown ids are ignored. Nothing depends on input
    order, so the same graph and seed give the same positions.
    """
    ids = sorted(set(nodes))
    n = len(ids)
    if n == 0:
        return {}
    rng = _rng(seed)
    xs = [rng.uniform(0.0, width) for _ in ids]
    ys = [rng.uniform(0.0, height) for _ in ids]
    if n == 1:
        return {ids[0]: (round(xs[0], 1), round(ys[0], 1))}
    index = {node: i for i, node in enumerate(ids)}
    links = sorted({(a, b, int(d)) for a, b, d in edges if a != b and a in index and b in index})
    pairs = [(index[a], index[b], math.log1p(max(d, 0))) for a, b, d in links]
    k = math.sqrt(width * height / n)
    k2 = k * k
    start = max(width, height) / 10.0
    for step in range(iterations):
        temperature = start * (1.0 - step / iterations)
        dx = [0.0] * n
        dy = [0.0] * n
        for i in range(n):
            xi, yi = xs[i], ys[i]
            for j in range(i + 1, n):
                ox, oy = xi - xs[j], yi - ys[j]
                dist2 = ox * ox + oy * oy
                if dist2 < 1e-6:
                    # Coincident points: push apart along a fixed direction from the pair's order.
                    ox, oy, dist2 = 0.01, 0.01 * ((i + j) % 3 - 1), 0.0001 + 0.0001 * ((i + j) % 3 - 1) ** 2
                force = k2 / dist2
                dx[i] += ox * force
                dy[i] += oy * force
                dx[j] -= ox * force
                dy[j] -= oy * force
        for i, j, weight in pairs:
            ox, oy = xs[i] - xs[j], ys[i] - ys[j]
            dist = math.sqrt(ox * ox + oy * oy)
            if dist == 0.0:
                continue
            force = dist / k * weight
            dx[i] -= ox * force
            dy[i] -= oy * force
            dx[j] += ox * force
            dy[j] += oy * force
        for i in range(n):
            length = math.sqrt(dx[i] * dx[i] + dy[i] * dy[i])
            if length > 0.0:
                move = min(length, temperature) / length
                xs[i] += dx[i] * move
                ys[i] += dy[i] * move
            xs[i] = min(max(xs[i], 0.0), width)
            ys[i] = min(max(ys[i], 0.0), height)
    return {node: (round(xs[i], 1), round(ys[i], 1)) for i, node in enumerate(ids)}


def _region_colours(nodes: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    regions = sorted({n["region"] for n in nodes if n["kind"] == "in_corpus" and n["region"] is not None})
    out = [{"region": r, "colour": PALETTE[i % len(PALETTE)]} for i, r in enumerate(regions)]
    if any(n["kind"] == "in_corpus" and n["region"] is None for n in nodes):
        out.append({"region": None, "colour": NO_REGION_COLOUR})
    return out


def _analyses_ran(store: GraphStore) -> list[str]:
    return [str(a) for a in (run_node(store).get("analyses_ran") or [])]


def build_graph_view(store: GraphStore, seed: str | None, *, width: int = WIDTH, height: int = HEIGHT,
                     iterations: int = ITERATIONS) -> dict[str, Any]:
    """The precomputed source view for ``report.json`` (Requirements 28.5, 40.1-40.9).

    Nodes carry ``id``, ``label``, ``kind`` (``in_corpus``, ``outside``,
    ``primary`` or ``unnamed``), ``region``, ``documents``, ``pagerank`` and
    their position ``x``, ``y``. Edges carry ``from``, ``to``, ``documents``
    (distinct counted citing documents), sorted ``kinds`` and ``width``. When
    the language analysis ran, every source with counted documents that use
    unnamed sources gets an edge to one ``unnamed`` placeholder node. The
    legend lists one entry per kind present with its shape, and one colour
    per region among the in-corpus sources (no region last, in grey).
    """
    nodes: dict[str, dict[str, Any]] = {}
    for row in store.read("citation_graph_nodes", {"limit": NO_LIMIT}):
        if row["id"] in nodes:
            continue
        nodes[row["id"]] = {"id": row["id"], "label": row["label"], "kind": row["kind"], "region": row["region"],
                            "documents": int(row["documents"] or 0), "pagerank": float(row["pagerank"] or 0.0)}
    edges = [{"from": r["from"], "to": r["to"], "documents": int(r["documents"]),
              "kinds": sorted(str(k) for k in (r["kinds"] or []) if k is not None)}
             for r in store.read("citation_graph", {"limit": NO_LIMIT})]
    if "language" in _analyses_ran(store):
        ties = store.read("unnamed_ties", {"limit": NO_LIMIT})
        if ties:
            nodes.setdefault(UNNAMED_ID, {"id": UNNAMED_ID, "label": KIND_LABELS["unnamed"], "kind": "unnamed",
                                          "region": None, "documents": 0, "pagerank": 0.0})
            edges.extend({"from": r["source"], "to": UNNAMED_ID, "documents": int(r["documents"]),
                          "kinds": ["unnamed"]} for r in ties)
    edges = [e for e in edges if e["from"] in nodes and e["to"] in nodes]
    edges.sort(key=lambda e: (e["from"], e["to"]))
    for edge in edges:
        edge["width"] = round(edge_width(edge["documents"]), 3)
    positions = layout(nodes, [(e["from"], e["to"], e["documents"]) for e in edges], seed=seed or "",
                       width=width, height=height, iterations=iterations)
    out_nodes = []
    for node_id in sorted(nodes):
        x, y = positions[node_id]
        out_nodes.append({**nodes[node_id], "x": x, "y": y})
    kinds = [k for k in SHAPES if any(n["kind"] == k for n in out_nodes)]
    legend = {"kinds": [{"kind": k, "shape": SHAPES[k], "label": KIND_LABELS[k]} for k in kinds],
              "regions": _region_colours(out_nodes)}
    return {"nodes": out_nodes, "edges": edges, "seed": seed, "width": width, "height": height, "legend": legend}
