"""The ``search`` subcommand: documents and sentences matching a text, through Relate's indexes (Requirements 1.1,
49.7-49.11).

``tracehound search <run> "<text>" [--kind documents|sentences|both] [--limit N]``
opens the run's graph read-only and lists:

- documents: full-text hits over the document headline and summary index and
  the full-text index, one row per document with its best score;
- sentences: the subject sentences nearest to the text in the sentence
  embedding vector index, each with the claim its document carries through it,
  if any.

The text is turned into plain lowercase word terms before it reaches the
full-text index, so quotes, brackets and operator characters cannot break the
index's query parser. The same graph and text give the same hits in the same
order. The graph is never written. Empty text exits USAGE; a graph held by a
writer exits LOCKED.

``tracehound search <run> --like <document id> [--limit N]`` lists instead the
other documents whose subject sentences are nearest to that document's in the
sentence embedding vector index, one row per document with its best score,
ordered by score, then id. An id the graph does not hold exits USAGE.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tracehound.analyse.embed import HashedEmbedder
from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import UsageError
from tracehound.graph.interface import GraphStore

KINDS = ("documents", "sentences", "both")
DEFAULT_KIND = "both"
DEFAULT_LIMIT = 20

_WORD = re.compile(r"\w+")


def full_text_terms(text: str) -> str:
    """``text`` as lowercase word terms separated by spaces, safe for the full-text query parser.

    Lowercasing keeps words such as AND, OR and NOT from being read as operators;
    every other character (quotes, brackets, ``+ - ! ~ ^ * ? : \\ /``) is dropped.
    """
    return " ".join(word.lower() for word in _WORD.findall(text))


def search(store: GraphStore, text: str, *, kind: str = DEFAULT_KIND, limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """Documents and sentences matching ``text`` (Requirements 49.7-49.10).

    ``kind`` picks ``documents``, ``sentences`` or ``both``; the other list is empty.
    """
    if kind not in KINDS:
        raise UsageError(f"--kind must be one of {', '.join(KINDS)}, not {kind!r}", code="usage.arguments",
                         field="kind")
    if not text or not text.strip():
        raise UsageError("search needs a text to search for; the text is empty", code="usage.search", field="text")
    result: dict[str, Any] = {"documents": [], "sentences": []}
    if kind in ("documents", "both"):
        terms = full_text_terms(text)
        if terms and limit > 0:
            result["documents"] = store.read("search_texts", {"q": terms, "limit": limit})
    if kind in ("sentences", "both") and limit > 0:
        vector = HashedEmbedder().embed([text])[0]
        if any(vector):
            result["sentences"] = store.read("search_sentences", {"vector": vector, "limit": limit})
    return result


def similar(store: GraphStore, doc_id: str, limit: int = DEFAULT_LIMIT) -> list[dict[str, Any]]:
    """Other documents whose subject sentences are nearest to those of ``doc_id`` in the sentence embedding
    vector index, one row per document with its best score, ordered by score, then id.

    Raises ``UsageError`` when the graph holds no such document.
    """
    if not store.read("document_summary", {"id": doc_id}):
        raise UsageError(f"no document with id {doc_id!r} in the run's graph", code="usage.search", field="like")
    if limit <= 0:
        return []
    return store.read("similar_documents", {"id": doc_id, "limit": limit})


def _value(value: Any) -> str:
    return "-" if value is None or value == "" else str(value)


def search_text(result: Mapping[str, Any]) -> str:
    """Plain-text sections for a search result."""
    lines = [f"documents: {len(result['documents'])}"]
    for row in result["documents"]:
        lines.append(f"  {row['score']:.2f} {row['id']}, source {_value(row.get('source'))}, "
                     f"date {_value(row.get('date'))}, {_value(row.get('headline'))}")
    lines += ["", f"sentences: {len(result['sentences'])}"]
    for row in result["sentences"]:
        claim = f", claim {row['claim']}" if row.get("claim") else ""
        lines.append(f"  {row['score']:.2f} {row['key']}, source {_value(row.get('source'))}, "
                     f"date {_value(row.get('date'))}{claim}: {_value(row.get('text'))}")
    return "\n".join(lines)


def _search_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound search <run> "<text>"`` (Requirements 1.1, 49.7-49.11)."""
    from tracehound.graph.interface import open_store  # noqa: PLC0415
    from tracehound.runs import check_run_name, graph_path, read_manifest  # noqa: PLC0415

    if args.limit < 0:
        raise UsageError("--limit must be a whole number of at least 0", code="usage.arguments", field="limit")
    like = args.like
    if like is not None and args.text and args.text.strip():
        raise UsageError("give either a text to search for or --like <document id>, not both",
                         code="usage.arguments", field="like")
    if like is not None and not like.strip():
        raise UsageError("--like needs a document id; the id is empty", code="usage.search", field="like")
    if like is None and (not args.text or not args.text.strip()):
        raise UsageError("search needs a text to search for; the text is empty", code="usage.search", field="text")
    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    if not graph_path(run_dir).is_file():
        raise UsageError(f"run {run_dir.name!r} has no graph file {graph_path(run_dir).name}; run init first",
                         code="usage.run", field="run")
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        if like is not None:
            result = {"like": like, "documents": similar(store, like, args.limit), "sentences": []}
        else:
            result = search(store, args.text, kind=args.kind, limit=args.limit)
        latest = store.read("run_info")
    finally:
        store.close()
    generation = int(latest[0]["generation"]) if latest else None
    return CommandResult(result=result, run=run_dir.name, generation=generation, text=search_text(result))


def _configure_search(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("text", nargs="?", default="", help="text to search for")
    parser.add_argument("--kind", choices=KINDS, default=DEFAULT_KIND,
                        help=f"search documents, sentences or both (default {DEFAULT_KIND})")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, metavar="N",
                        help=f"list at most N documents and N sentences (default {DEFAULT_LIMIT})")
    parser.add_argument("--like", metavar="ID", default=None,
                        help="list the documents whose subject sentences are nearest to those of document ID")


register(Command(name="search", help="find documents and subject sentences matching a text, or documents like "
                                     "another document, in the run's graph",
                 configure=_configure_search, handler=_search_handler))


__all__ = ["DEFAULT_KIND", "DEFAULT_LIMIT", "KINDS", "full_text_terms", "search", "search_text", "similar"]
