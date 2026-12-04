"""The ``cite`` subcommand: citations of every kept document written as CITES edges (Requirements 4.3, 4.8,
9.11, 13.3, 17.1-17.10).

``tracehound cite <run>`` reads the extracted documents from
``collect/extracted.jsonl`` for the documents the graph holds with status
``ok``, asks the adapter for their citations and resolves them with the
citation core (``tracehound.analyse.citations``). No model is used. Nothing is
fetched, except by an adapter that defines the optional ``citation_details``
hook (the papers adapter's citation purposes), through the shared fetcher over
the run's cache; ``--offline`` reads only from that cache.

The documents' outgoing CITES edges are removed and written again in one
transaction, so running ``cite`` again over the same graph leaves it
unchanged; collected documents whose status is no longer ``ok`` lose their
outgoing CITES edges. Cited sources outside the corpus are merged as Sources that are
not in the corpus; primary documents cited by URL are merged as Documents of
type ``primary`` with status ``reference``, not counted, with their Source and
PUBLISHED relationship. ``analyse/citations.jsonl`` holds every edge in a
fixed order.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from tracehound.adapters.base import PRIMARY_TYPE, CitationContext
from tracehound.analyse.citations import (
    CITATION_FOUND_BY,
    CitationBatch,
    SourceNameMatcher,
    bare_host,
    find_all_citations,
    primary_source_row,
    site_source_row,
)
from tracehound.cli import Command, CommandResult, Context, register
from tracehound.collect.records import ExtractedDocument, Link, Reference, doc_id
from tracehound.collect.rows import document_row, source_row
from tracehound.graph.interface import GraphStore

ANALYSE_DIR = "analyse"
CITATIONS_FILE = "citations.jsonl"
EXTRACTED_FILE = Path("collect") / "extracted.jsonl"

_DOC_FIELDS = tuple(ExtractedDocument.__dataclass_fields__)
_TUPLE_FIELDS = ("external_ids", "authors", "sentences")


def _link(value: Any) -> Any:
    if isinstance(value, Mapping):
        return Link(str(value.get("href")), str(value.get("anchor_text") or ""), value.get("sentence_index"))
    return value


def _reference(value: Any) -> Any:
    if isinstance(value, Mapping):
        return Reference(value.get("external_id"), value.get("canonical_url"))
    return value


def document_from_row(row: Mapping[str, Any]) -> ExtractedDocument:
    """An extracted document rebuilt from one ``extracted.jsonl`` row."""
    values = {name: row.get(name) for name in _DOC_FIELDS}
    for name in _TUPLE_FIELDS:
        values[name] = tuple(values[name] or ())
    values["links"] = tuple(_link(v) for v in row.get("links") or ())
    values["references"] = tuple(_reference(v) for v in row.get("references") or ())
    return ExtractedDocument(**values)


def kept_documents(run_dir: Path, ok_ids: set[str]) -> list[ExtractedDocument]:
    """The latest extracted row of each kept document the graph holds with status ``ok``, ordered by id."""
    from tracehound.collect.run import read_jsonl  # noqa: PLC0415

    latest: dict[str, Mapping[str, Any]] = {}
    for row in read_jsonl(Path(run_dir) / EXTRACTED_FILE):
        if row.get("outcome") != "kept" or row.get("id") not in ok_ids:
            continue
        held = latest.get(row["id"])
        if held is None or int(row.get("generation") or 0) >= int(held.get("generation") or 0):
            latest[row["id"]] = row
    return [document_from_row(latest[k]) for k in sorted(latest)]


def _corpus(targets: Sequence[Mapping[str, Any]]) -> tuple[dict[str, str], dict[str, str]]:
    by_url: dict[str, str] = {}
    by_external: dict[str, str] = {}
    for row in targets:
        if row.get("canonical_url"):
            by_url.setdefault(row["canonical_url"], row["id"])
    for row in targets:
        for url in row.get("copy_urls") or ():
            by_url.setdefault(url, row["id"])
        for ext in row.get("external_ids") or ():
            by_external.setdefault(ext, row["id"])
    return by_url, by_external


def _edge_rows(batch: CitationBatch) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    to_docs, to_sources = [], []
    for c in batch.citations:
        row = {"from_id": c.from_id, "kind": c.kind, "resolution": c.resolution, "evidence": c.evidence,
               "count": c.count, "sentence_indexes": list(c.sentence_indexes), "later": c.later}
        if c.to_document is not None:
            to_docs.append(row | {"to_id": c.to_document})
        else:
            to_sources.append(row | {"to_key": c.to_source})
    return to_docs, to_sources


def cite(config: Any, adapter: Any, store: GraphStore, run_dir: Path, profiles: Mapping[str, Any],
         generation: int, fetcher: Any = None) -> dict[str, Any]:
    """Find, resolve and write the citations of every kept document; returns the stage result. ``fetcher`` is
    used only by an adapter's optional ``citation_details`` hook (built over the run's cache when not given)."""
    from tracehound.collect.run import write_jsonl  # noqa: PLC0415

    targets = store.read("citation_targets")
    by_url, by_external = _corpus(targets)
    in_graph = {r["id"] for r in targets}
    dates = {r["id"]: r.get("date") for r in targets}
    ok_ids = {r["id"] for r in targets if r.get("status") == "ok"}
    docs = kept_documents(run_dir, ok_ids)

    shipped = getattr(adapter, "shipped_sources", None)
    matcher = SourceNameMatcher(profiles, config.cited_sources, tuple(shipped()) if callable(shipped) else ())
    ctx = CitationContext(corpus_by_url=by_url, corpus_by_external_id=by_external, profiles=profiles,
                          cited_sources=config.cited_sources, primary=config.primary, matcher=matcher)
    known_sources = {r["key"] for r in store.read("source_keys")}
    batch = find_all_citations(docs, adapter, ctx, target_dates=dates, known_sources=known_sources)

    targeted = {c.to_document for c in batch.citations if c.to_document is not None}
    source_rows: dict[str, dict[str, Any]] = {r["key"]: source_row(r) for r in batch.new_sources}
    doc_rows: list[dict[str, Any]] = []
    published: list[dict[str, Any]] = []
    created: list[str] = []
    for cited in batch.cited_documents:
        did = doc_id(cited.canonical_url)
        if did not in targeted:
            continue
        host = bare_host(cited.canonical_url)
        src = (primary_source_row(host, ctx) if cited.type == PRIMARY_TYPE
               else site_source_row(cited.source_hint or host))
        source_rows.setdefault(src["key"], source_row(src))
        if did not in in_graph:
            created.append(did)
        doc_rows.append(document_row(
            id=did, status="reference", counted=False, type=cited.type, reason=None, url=cited.canonical_url,
            canonical_url=cited.canonical_url, external_ids=list(cited.external_ids), found_by=CITATION_FOUND_BY,
            access="direct", generation=generation, copies=0, copy_sources=[], copy_urls=[]))
        published.append({"source_key": src["key"], "document_id": did})

    to_docs, to_sources = _edge_rows(batch)
    # Kept documents get their edges again; collected documents no longer ok (now unreadable, say) keep none.
    cleared = sorted({d.id for d in docs}
                     | {r["id"] for r in targets if r.get("status") not in ("ok", "reference")})
    with store.transaction():
        store.write("upsert_sources", [source_rows[k] for k in sorted(source_rows)])
        store.write("upsert_documents", sorted(doc_rows, key=lambda r: r["id"]))
        store.write("upsert_published", sorted(published, key=lambda r: (r["source_key"], r["document_id"])))
        store.run("delete_cites_from", {"ids": cleared})
        store.write("upsert_cites_doc", to_docs)
        store.write("upsert_cites_source", to_sources)

    write_jsonl(Path(run_dir) / ANALYSE_DIR / CITATIONS_FILE, [c.as_row() for c in batch.citations])
    result = {
        "documents": len(docs),
        "citations": len(batch.citations),
        "by_kind": dict(sorted(Counter(c.kind for c in batch.citations).items())),
        "by_resolution": dict(sorted(Counter(c.resolution for c in batch.citations).items())),
        "new_sources": sorted(k for k in source_rows if k not in known_sources),
        "primary_documents": sorted(created),
    }
    hook = getattr(adapter, "citation_details", None)
    if callable(hook):
        result |= _citation_purposes(hook, config, adapter, store, run_dir, docs, batch, targets, profiles,
                                     generation, fetcher)
    return result


def _citation_purposes(hook: Any, config: Any, adapter: Any, store: GraphStore, run_dir: Path,
                       docs: Sequence[ExtractedDocument], batch: CitationBatch, targets: Sequence[Mapping[str, Any]],
                       profiles: Mapping[str, Any], generation: int, fetcher: Any) -> dict[str, int]:
    """Reference citations labelled through the adapter's optional ``citation_details`` hook; returns the counts
    ``purpose_found`` and ``purpose_unknown`` (reference citations to documents without a purpose)."""
    pairs = sorted({(c.from_id, c.to_document) for c in batch.citations
                    if c.kind == "reference" and c.to_document is not None})
    counted = {t.name for t in adapter.document_types if t.counted}
    external = {r["id"]: tuple(r.get("external_ids") or ()) for r in targets}
    refs: dict[str, dict[str, tuple[str, ...]]] = {}
    for from_id, to_id in pairs:
        refs.setdefault(from_id, {})[to_id] = external.get(to_id, ())
    papers = [{"id": d.id, "external_ids": tuple(d.external_ids), "references": refs[d.id]}
              for d in docs if d.type in counted and d.id in refs]
    details = []
    if papers:
        if fetcher is None:
            from tracehound.collect.fetch import Fetcher  # noqa: PLC0415
            from tracehound.collect.run import CACHE_DIR  # noqa: PLC0415
            fetcher = Fetcher(config.collect, Path(run_dir) / CACHE_DIR, generation)
        wanted = set(pairs)
        details = [d for d in hook(papers, fetcher, config.adapter_settings, profiles) if (d.from_id, d.to_id) in wanted]
    rows = [{"from_id": d.from_id, "to_id": d.to_id, "purpose": list(d.purpose), "influential": bool(d.influential),
             "contexts": list(d.contexts)} for d in details]
    if rows:
        with store.transaction():
            store.write("set_cites_purpose", rows)
    found = len({(d.from_id, d.to_id) for d in details if d.purpose})
    return {"purpose_found": found, "purpose_unknown": len(pairs) - found}


def _cite_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound cite <run>`` (Requirements 4.3, 4.8, 9.11, 13.3, 17.1-17.10)."""
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.config import load_run_config  # noqa: PLC0415
    from tracehound.profiles import load_run_profiles  # noqa: PLC0415
    from tracehound.runs import CONFIG_NAME, StageOutcome, check_run_name, read_manifest, run_stage  # noqa: PLC0415

    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    config = load_run_config(run_dir / CONFIG_NAME)
    adapter = get_adapter(config.adapter)

    def body(sctx: Any) -> Any:
        profiles = {k: p for k, p in load_run_profiles(sctx.sources_dir, run_dir).items()
                    if p.adapter == config.adapter}
        fetcher = None
        if getattr(args, "offline", False):
            from tracehound.collect.fetch import Fetcher  # noqa: PLC0415
            from tracehound.collect.run import CACHE_DIR  # noqa: PLC0415
            fetcher = Fetcher(config.collect, run_dir / CACHE_DIR, sctx.generation, offline=True)
        return StageOutcome(result=cite(config, sctx.adapter, sctx.store, run_dir, profiles, sctx.generation,
                                        fetcher))

    outcome = run_stage("cite", run_dir, adapter, body, reads_profiles=True)
    if outcome.text is None and "citations" in outcome.result:
        r = outcome.result
        kinds = ", ".join(f"{n} {k}" for k, n in r["by_kind"].items()) or "none"
        outcome.text = (f"cite: {r['citations']} citations from {r['documents']} documents ({kinds}); "
                        f"{len(r['new_sources'])} new sources, {len(r['primary_documents'])} primary documents")
    return outcome


def _configure_cite(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--offline", action="store_true", default=False,
                        help="adapter lookups made while citing read only from the run's cache")


register(Command(name="cite", help="find and resolve the citations of every collected document",
                 configure=_configure_cite, handler=_cite_handler))


__all__ = ["ANALYSE_DIR", "CITATIONS_FILE", "cite", "document_from_row", "kept_documents"]
