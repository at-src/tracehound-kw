"""The browser explorer's query bundle and its graph loading (Requirements 31.1-31.7).

The explorer runs Relate's WebAssembly build in a dedicated module worker
with an in-memory store. It loads the run's ``graph.json`` into that store
with the ``explorer_load_*`` write queries and then runs the saved read
queries listed in ``EXPLORER_QUERIES``, or a statement typed by the reader.

``copy_saved_queries`` writes ``explorer-queries.json`` into the report
folder: the schema statements for the exported labels, the loading
statements and the saved queries, each as the exact text of its ``.cypher``
file. ``load_graph`` loads ``graph.json`` data into a store from Python with
the same loading statements, so the tests check the text the browser runs.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tracehound.graph.interface import GraphStore, default_loader

QUERIES_FILE = "explorer-queries.json"
BUNDLE_VERSION = 1
BATCH_SIZE = 500
NODE_LOADER = "explorer_load_nodes"

# Labels that graph.json leaves out (full text and subject sentences stay in the .rl file).
EXCLUDED_LABELS = ("Text", "Sentence")

# (start label, end label) -> the query that loads relationships between them.
REL_LOADERS: dict[tuple[str, str], str] = {
    ("Document", "Claim"): "explorer_load_rels_document_claim",
    ("Document", "Document"): "explorer_load_rels_document_document",
    ("Document", "Source"): "explorer_load_rels_document_source",
    ("Document", "Statement"): "explorer_load_rels_document_statement",
    ("Source", "Document"): "explorer_load_rels_source_document",
}

# Saved read queries over the exported labels that the explorer offers, in menu order.
EXPLORER_QUERIES: tuple[str, ...] = (
    "run_summary", "documents_list", "document_summary", "upstream", "downstream", "reach", "reach_of",
    "shortest_path", "cites_from", "citation_edges", "first_reporter", "origin", "claim_spread", "claim_reach",
    "claim_carriers", "source_ranking", "source_citation_share", "source_table", "timeline_daily",
)

_SCHEMA_LABEL = re.compile(r"\bFOR\s*\(\s*\w+\s*:\s*(\w+)\s*\)")


@dataclass(frozen=True)
class LoadCounts:
    """What ``load_graph`` loaded: nodes, relationships, and relationships it could not place."""

    nodes: int
    relationships: int
    skipped: int


def schema_statements() -> list[dict[str, str]]:
    """The schema files whose label is exported, in file order, as ``{name, text}``."""
    out = []
    for info, text in default_loader().schema():
        match = _SCHEMA_LABEL.search(text)
        if match and match.group(1) in EXCLUDED_LABELS:
            continue
        out.append({"name": info.name, "text": text})
    return out


def saved_queries() -> list[dict[str, Any]]:
    """The explorer's saved queries as ``{name, header, params, text}``; each must be a read query."""
    loader = default_loader()
    out = []
    for name in EXPLORER_QUERIES:
        info = loader.info(name)
        if info.is_write:
            raise ValueError(f"explorer query {name} is a write query")
        out.append({"name": name, "header": info.header, "params": list(info.params), "text": loader.load(name)})
    return out


def query_bundle() -> dict[str, Any]:
    """Everything the explorer runs, as the exact text of the query files."""
    loader = default_loader()
    return {
        "version": BUNDLE_VERSION,
        "batch_size": BATCH_SIZE,
        "excluded_labels": list(EXCLUDED_LABELS),
        "schema": schema_statements(),
        "nodes": {"name": NODE_LOADER, "text": loader.load(NODE_LOADER)},
        "relationships": [{"from": a, "to": b, "name": name, "text": loader.load(name)}
                          for (a, b), name in sorted(REL_LOADERS.items())],
        "saved": saved_queries(),
    }


def copy_saved_queries(report_dir: Path) -> Path:
    """Write ``explorer-queries.json`` into ``report_dir`` and return its path (Requirement 31.3)."""
    path = Path(report_dir) / QUERIES_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(query_bundle(), sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    path.write_bytes(text.encode("utf-8"))
    return path


def node_rows(graph: Mapping[str, Any]) -> list[dict[str, Any]]:
    """``graph.json`` nodes as loading rows ``{label, properties}``, in file order."""
    return [{"label": n["label"], "properties": dict(n.get("properties") or {})} for n in graph.get("nodes", [])]


def relationship_rows(graph: Mapping[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], int]:
    """``graph.json`` relationships grouped by loading query, and the count with no loading query."""
    groups: dict[str, list[dict[str, Any]]] = {}
    unplaced = 0
    for rel in graph.get("relationships", []):
        name = REL_LOADERS.get((rel["from_label"], rel["to_label"]))
        if name is None:
            unplaced += 1
            continue
        groups.setdefault(name, []).append({"type": rel["type"], "from_key": rel["from_key"],
                                            "to_key": rel["to_key"],
                                            "properties": dict(rel.get("properties") or {})})
    return groups, unplaced


def load_graph(store: GraphStore, graph: Mapping[str, Any], *, batch_size: int = BATCH_SIZE) -> LoadCounts:
    """Load ``graph.json`` data into an empty store with the explorer's loading statements (Requirement 31.2)."""
    store.ensure_schema()
    nodes = store.write(NODE_LOADER, node_rows(graph), batch_size=batch_size).nodes_created
    groups, skipped = relationship_rows(graph)
    rels = 0
    for name, rows in sorted(groups.items()):
        created = store.write(name, rows, batch_size=batch_size).relationships_created
        rels += created
        skipped += len(rows) - created
    return LoadCounts(nodes=nodes, relationships=rels, skipped=skipped)


__all__ = ["EXPLORER_QUERIES", "QUERIES_FILE", "REL_LOADERS", "LoadCounts", "copy_saved_queries", "load_graph",
           "node_rows", "query_bundle", "relationship_rows", "saved_queries", "schema_statements"]
