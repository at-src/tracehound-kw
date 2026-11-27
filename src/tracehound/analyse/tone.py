"""Tone scoring by three independent raters and the ``tone`` subcommand (Requirements 20.2, 20.3, 21.6-21.8,
22.1-22.11).

The items are the counted documents, ordered by id. Each item sent to the
model is its id and its headline and summary as stored in the graph (as
extracted, uncut), and nothing else. With ``--only-unrated``, and
always in a generation after the first, only documents with no tone yet are
rated.

Items go out in consecutive batches of ``model.tone_batch_size``. Every batch
is sent to three raters as three separate requests; each rater sees the batch
in its own deterministic order, shuffled with a seed built from the batch
number, the rater number and the run name. No request carries a score.

A response is valid when it is a JSON object whose only key is ``scores``,
holding one ``{"id", "score"}`` object for every batch id exactly once, no
other id, and integer scores from -2 to 2. An invalid response (or a failed
call) is retried once; a second failure marks that batch and rater as failed,
and its documents keep the other raters' scores. When the agent provider has
written requests that are not answered yet, nothing is written to the graph
and the stage exits AWAITING_MODEL listing them.

Each document gets ``tone`` (median of the scores present), ``tone_raters``,
``tone_spread`` (max minus min) and ``tone_scores``. ``tone_scores`` is stored
as a list of three integers in rater order with ``MISSING_SCORE`` (-99) for a
rater without a score, because a list of plain integers is stored and read back
unchanged by the store while a list holding nulls is not a clean property
value. The ``Run`` node gets the rater agreement over every document scored by
all three raters, the failed batch count and the model usage.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import random
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tracehound.cli import Command, CommandResult, Context, register
from tracehound.errors import ExitCode, UsageError
from tracehound.model.delimit import delimit, load_prompt
from tracehound.model.log import CallLog
from tracehound.model.provider import (
    AwaitingResponse,
    ModelCallError,
    ModelProvider,
    ModelRequest,
    Plan,
    content_hash,
    make_provider,
    require_approval,
)

if TYPE_CHECKING:
    from tracehound.graph.interface import GraphStore
    from tracehound.runs import StageContext, StageOutcome

STAGE = "tone"
RATERS = (1, 2, 3)
MIN_SCORE, MAX_SCORE = -2, 2
MISSING_SCORE = -99
MAX_ATTEMPTS = 2
PROMPT_NAME = "tone.system"
USER_PROMPT_NAME = "tone.user"
RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"scores": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "string"}, "score": {"type": "integer", "minimum": MIN_SCORE,
                                                           "maximum": MAX_SCORE}},
        "required": ["id", "score"]}}},
    "required": ["scores"],
}


class ValidationError(ValueError):
    """A tone response that does not meet the response rules; the message gives the reason (Requirement 22.5)."""


@dataclass(frozen=True)
class ToneItem:
    """One document as the model sees it: id, headline and summary only."""

    id: str
    headline: str
    summary: str


@dataclass(frozen=True)
class ToneResult:
    """The scores of one document: ``scores`` in rater order with ``None`` for a missing one."""

    id: str
    scores: tuple[int | None, int | None, int | None]
    median: float | None
    raters: int
    spread: int | None


@dataclass(frozen=True)
class ToneAgreement:
    """Agreement among documents scored by all three raters; NaN shares when there are none (Requirement 22.8)."""

    rated_by_three: int
    exact: float
    within_one: float


# ---------------------------------------------------------------------------
# Items, batches and requests
# ---------------------------------------------------------------------------


def tone_items(store: GraphStore, *, only_unrated: bool) -> list[ToneItem]:
    """The counted documents to rate, ordered by id, with the headline and summary stored in the graph
    (Requirements 22.1, 22.10)."""
    rows = store.read("untoned_documents" if only_unrated else "tone_documents")
    items = [ToneItem(id=str(r["id"]), headline=str(r.get("headline") or ""),
                      summary=str(r.get("summary") or "")) for r in rows]
    return sorted(items, key=lambda i: i.id)


def tone_batches(items: Sequence[ToneItem], tone_batch_size: int) -> list[list[ToneItem]]:
    """Consecutive batches of ``tone_batch_size`` items; only the last may be smaller (Requirement 22.2)."""
    if tone_batch_size < 1:
        raise ValueError("tone_batch_size must be at least 1")
    return [list(items[i:i + tone_batch_size]) for i in range(0, len(items), tone_batch_size)]


def rater_order(batch: Sequence[ToneItem], batch_index: int, rater: int, run_seed: str) -> list[ToneItem]:
    """The batch in rater ``rater``'s order: a shuffle seeded by the batch number, the rater and the run name
    (Requirement 22.3). The same arguments always give the same order."""
    seed = hashlib.sha256(f"{run_seed}\n{batch_index}\n{rater}".encode()).hexdigest()
    order = list(batch)
    random.Random(seed).shuffle(order)
    return order


def request_id(generation: int, batch_index: int, rater: int, user: str) -> str:
    """``tone-g<gen>-<batch>-r<rater>-h<content hash of the user text>``."""
    return f"{STAGE}-g{generation:04d}-{batch_index:04d}-r{rater}-h{content_hash(user)}"


def user_message(subject: str, items: Sequence[ToneItem]) -> str:
    """The instruction from ``tone.user.txt`` and the delimited items; only id, headline and summary are quoted
    (Requirements 21.6, 22.1)."""
    block = delimit([{"id": i.id, "headline": i.headline, "summary": i.summary} for i in items])
    return load_prompt(USER_PROMPT_NAME).rstrip("\n").format(subject=subject, block=block)


def tone_request(generation: int, batch_index: int, rater: int, subject: str, batch: Sequence[ToneItem],
                 run_seed: str, *, attempt: int = 1, system: str | None = None) -> ModelRequest:
    """The request of one batch and rater (Requirements 20.2, 22.3, 22.4)."""
    user = user_message(subject, rater_order(batch, batch_index, rater, run_seed))
    return ModelRequest(request_id=request_id(generation, batch_index, rater, user), stage=STAGE,
                        system=system if system is not None else load_prompt(PROMPT_NAME),
                        user=user, response_schema=RESPONSE_SCHEMA, attempt=attempt)


def plan_requests(batches: Sequence[Sequence[ToneItem]], generation: int, subject: str,
                  run_seed: str) -> list[ModelRequest]:
    """The first-attempt requests of every batch and rater, batch by batch."""
    system = load_prompt(PROMPT_NAME)
    return [tone_request(generation, b, rater, subject, batch, run_seed, system=system)
            for b, batch in enumerate(batches, start=1) for rater in RATERS]


# ---------------------------------------------------------------------------
# Validation and aggregation
# ---------------------------------------------------------------------------


def validate_tone_response(raw: str, batch_ids: Sequence[str]) -> list[tuple[str, int]]:
    """The ``(id, score)`` pairs of a valid response, in batch order; raises ``ValidationError`` otherwise
    (Requirement 22.5)."""
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"response is not JSON: {exc}") from None
    if not isinstance(data, dict):
        raise ValidationError("response is not a JSON object")
    if set(data) != {"scores"}:
        raise ValidationError("response must have exactly one key, scores")
    scores = data["scores"]
    if not isinstance(scores, list):
        raise ValidationError("scores is not a list")
    wanted = set(batch_ids)
    found: dict[str, int] = {}
    for entry in scores:
        if not isinstance(entry, dict) or set(entry) != {"id", "score"}:
            raise ValidationError("every scores entry must be an object with exactly id and score")
        ident, score = entry["id"], entry["score"]
        if not isinstance(ident, str) or ident not in wanted:
            raise ValidationError(f"id {ident!r} is not in the batch")
        if ident in found:
            raise ValidationError(f"id {ident!r} appears more than once")
        if isinstance(score, bool) or not isinstance(score, int) or not MIN_SCORE <= score <= MAX_SCORE:
            raise ValidationError(f"score {score!r} for id {ident!r} is not an integer from -2 to 2")
        found[ident] = score
    missing = [i for i in batch_ids if i not in found]
    if missing:
        raise ValidationError(f"ids missing from the response: {', '.join(missing)}")
    return [(i, found[i]) for i in batch_ids]


def tone_result(ident: str, scores: Sequence[int | None]) -> ToneResult:
    present = [s for s in scores if s is not None]
    a, b, c = (list(scores) + [None, None, None])[:3]
    return ToneResult(id=ident, scores=(a, b, c),
                      median=float(statistics.median(present)) if present else None,
                      raters=len(present), spread=max(present) - min(present) if present else None)


def aggregate(results_by_rater: Mapping[int, Mapping[str, int]], ids: Sequence[str]) -> list[ToneResult]:
    """One ``ToneResult`` per id, sorted by id, from the valid scores of each rater (Requirements 22.6, 22.7)."""
    return [tone_result(i, [results_by_rater.get(r, {}).get(i) for r in RATERS]) for i in sorted(set(ids))]


def agreement(results: Sequence[ToneResult]) -> ToneAgreement:
    """Share of three-rater documents with spread 0 (exact) and spread at most 1 (within one) (Requirement
    22.8)."""
    three = [r for r in results if r.raters == 3]
    if not three:
        return ToneAgreement(0, math.nan, math.nan)
    return ToneAgreement(len(three), sum(r.spread == 0 for r in three) / len(three),
                         sum((r.spread or 0) <= 1 for r in three) / len(three))


def set_tone_row(result: ToneResult) -> dict[str, Any]:
    return {"id": result.id, "tone": result.median, "tone_raters": result.raters, "tone_spread": result.spread,
            "tone_scores": [MISSING_SCORE if s is None else s for s in result.scores]}


def result_from_row(row: Mapping[str, Any]) -> ToneResult:
    """A ``ToneResult`` rebuilt from one ``tone_rows`` row."""
    stored = list(row.get("tone_scores") or [])
    return tone_result(str(row["id"]), [None if s is None or int(s) == MISSING_SCORE else int(s) for s in stored])


def _nan_to_none(value: float) -> float | None:
    return None if math.isnan(value) else value


# ---------------------------------------------------------------------------
# The stage
# ---------------------------------------------------------------------------


@dataclass
class _Pending:
    request_id: str
    prompt: str
    response: str


def _rate(provider: ModelProvider, log: CallLog, request: ModelRequest,
          batch_ids: Sequence[str]) -> list[tuple[str, int]] | None:
    """Send ``request`` (and its retry); the valid pairs, or ``None`` after the second failure.

    Raises ``AwaitingResponse`` when the agent has not answered an attempt yet.
    """
    for attempt in range(1, MAX_ATTEMPTS + 1):
        req = dataclasses.replace(request, attempt=attempt)
        try:
            response = provider.complete(req)
            log.record(req, response)
            pairs = validate_tone_response(response.raw_text, batch_ids)
        except (ModelCallError, ValidationError) as exc:
            error = exc.message if isinstance(exc, ModelCallError) else str(exc)
            if attempt == MAX_ATTEMPTS:
                log.failed(req, error)
                return None
            if isinstance(exc, ModelCallError):
                log.error(req, error)
            else:
                log.invalid(req, error)
            continue
        log.parsed(req, {"scores": [{"id": i, "score": s} for i, s in pairs]})
        return pairs
    return None


def tone_stage(ctx: StageContext, provider: ModelProvider, *, subject: str, tone_batch_size: int,
               only_unrated: bool = False, approved: bool = False) -> StageOutcome:
    """The body of the ``tone`` stage (Requirements 20.2, 20.3, 22.1-22.11).

    Raises ``NotApproved`` before any call when the provider is paid and the
    calls are not approved.
    """
    from tracehound.runs import StageOutcome  # noqa: PLC0415

    store = ctx.store
    items = tone_items(store, only_unrated=only_unrated or ctx.generation > 1)
    batches = tone_batches(items, tone_batch_size)
    requests = plan_requests(batches, ctx.generation, subject, ctx.run)
    plan = Plan.for_requests(requests)
    if requests:
        require_approval(provider, plan, approved=approved, plan_only=False)

    log = CallLog(ctx.run_dir, ctx.generation)
    by_rater: dict[int, dict[str, int]] = {r: {} for r in RATERS}
    pending: list[_Pending] = []
    failed = 0
    for index, request in enumerate(requests):
        batch = batches[index // len(RATERS)]
        rater = RATERS[index % len(RATERS)]
        try:
            pairs = _rate(provider, log, request, [i.id for i in batch])
        except AwaitingResponse as exc:
            pending.append(_Pending(exc.request_id, Path(exc.prompt_path).as_posix(),
                                    Path(exc.response_path).as_posix()))
            continue
        if pairs is None:
            failed += 1
        else:
            by_rater[rater].update(pairs)

    if pending:
        result = {"documents": len(items), "batches": len(batches), "pending": [asdict(p) for p in pending]}
        return StageOutcome(result=result, exit_code=ExitCode.AWAITING_MODEL,
                            warnings=[f"{len(pending)} tone requests await answers from the agent"])

    results = aggregate(by_rater, [i.id for i in items])
    if results:
        store.write("set_tone", [set_tone_row(r) for r in results])
    agree = agreement([result_from_row(r) for r in store.read("tone_rows")])
    props = {
        "tone_exact_agreement": _nan_to_none(agree.exact),
        "tone_within_one_agreement": _nan_to_none(agree.within_one),
        "tone_rated_by_three": agree.rated_by_three,
        "tone_failed_batches": failed,
        "tone_prompt_sha256": hashlib.sha256(load_prompt(PROMPT_NAME).encode("utf-8")).hexdigest(),
    } | log.usage()
    store.run("upsert_run", {"id": ctx.run_id, "props": props})
    result = {
        "documents": len(items), "batches": len(batches), "requests": len(requests),
        "rated": sum(r.raters > 0 for r in results), "failed_batches": failed,
        "rated_by_three": agree.rated_by_three, "exact_agreement": props["tone_exact_agreement"],
        "within_one_agreement": props["tone_within_one_agreement"],
    }
    warnings = [f"{failed} tone batch requests failed after a retry; their documents keep the other raters' "
                "scores"] if failed else []
    return StageOutcome(result=result, exit_code=ExitCode.PARTIAL if failed else ExitCode.OK, warnings=warnings)


def imported_tone_stage(ctx: StageContext, rows: list[dict[str, Any]]) -> StageOutcome:
    """Three rater scores given with the data, loaded as they are (spec more-adapters, Requirement 5.4)."""
    from tracehound.runs import StageOutcome  # noqa: PLC0415

    ctx.store.write("set_tone", rows)
    agree = agreement([result_from_row(r) for r in ctx.store.read("tone_rows")])
    props = {"tone_exact_agreement": _nan_to_none(agree.exact),
             "tone_within_one_agreement": _nan_to_none(agree.within_one),
             "tone_rated_by_three": agree.rated_by_three, "tone_failed_batches": 0}
    ctx.store.run("upsert_run", {"id": ctx.run_id, "props": props})
    return StageOutcome(result={"documents": len(rows), "rated": len(rows), "requests": 0, "batches": 0,
                                "failed_batches": 0, "imported": True,
                                "rated_by_three": agree.rated_by_three,
                                "exact_agreement": props["tone_exact_agreement"],
                                "within_one_agreement": props["tone_within_one_agreement"]})


def tone_plan(run_dir: Path, adapter: Any, *, subject: str, tone_batch_size: int,
              only_unrated: bool) -> CommandResult:
    """``tone --plan``: the requests the stage would send, with no call and nothing written (Requirement 20.3).

    Applies the stage runner's order and domain checks against a read-only
    graph, so a plan never records a stage outcome.
    """
    from tracehound.analyse.registry import analyses_for_stage, skip_reason  # noqa: PLC0415
    from tracehound.graph.interface import open_store  # noqa: PLC0415
    from tracehound.runs import graph_path, missing_prerequisite, read_manifest  # noqa: PLC0415

    manifest = read_manifest(run_dir)
    if not graph_path(run_dir).is_file():
        raise UsageError(f"run {run_dir.name!r} has no graph file {graph_path(run_dir).name}; run init first",
                         code="usage.run", field="run")
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        runs = store.read("run_info")
        if not runs:
            raise UsageError(f"run {run_dir.name!r} has no Run node; run init first", code="usage.run",
                             field="run")
        generation = int(runs[0]["generation"])
        missing = missing_prerequisite(manifest, generation, STAGE)
        if missing is not None:
            raise UsageError(f"stage {STAGE} needs stage {missing} to finish first in generation {generation}; "
                             f"run {missing} first", code="usage.stage_order", field=missing)
        reasons = [r for spec in analyses_for_stage(STAGE) if (r := skip_reason(spec, adapter)) is not None]
        if reasons:
            reason = "; ".join(reasons)
            return CommandResult(result={"stage": STAGE, "skipped": True, "reason": reason, "plan": None},
                                 run=run_dir.name, generation=generation, text=f"{STAGE}: skipped: {reason}")
        items = tone_items(store, only_unrated=only_unrated or generation > 1)
    finally:
        store.close()
    plan = Plan.for_requests(plan_requests(tone_batches(items, tone_batch_size), generation, subject,
                                           run_dir.name))
    result = {"stage": STAGE, "skipped": False, "plan": {"requests": plan.requests,
                                                          "input_tokens": plan.input_tokens},
              "documents": len(items)}
    return CommandResult(result=result, run=run_dir.name, generation=generation,
                         text=f"{STAGE} plan: {plan.describe()} for {len(items)} documents; no call made")


def _tone_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound tone <run> [--plan] [--approve-model-calls] [--only-unrated]`` (Requirements 20.2, 20.3,
    22.1-22.11)."""
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.config import load_run_config  # noqa: PLC0415
    from tracehound.runs import CONFIG_NAME, check_run_name, read_manifest, run_stage  # noqa: PLC0415

    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    config = load_run_config(run_dir / CONFIG_NAME)
    adapter = get_adapter(config.adapter)
    settings = {"subject": config.subject.name, "tone_batch_size": config.model.tone_batch_size}
    if args.plan:
        return tone_plan(run_dir, adapter, only_unrated=args.only_unrated, **settings)

    provider = make_provider(config.model, run_dir)

    def body(sctx: Any) -> Any:
        hook = getattr(sctx.adapter, "imported_tone", None)
        imported = hook(config.adapter_settings) if callable(hook) else None
        if imported is not None:
            return imported_tone_stage(sctx, imported)
        return tone_stage(sctx, provider, only_unrated=args.only_unrated, approved=args.approve_model_calls,
                          **settings)

    outcome = run_stage(STAGE, run_dir, adapter, body)
    r = outcome.result
    if outcome.text is None and "pending" in r:
        lines = [f"tone: {len(r['pending'])} requests await answers; write each response.txt and run tone again"]
        lines += [f"  {p['request_id']}: {p['prompt']}" for p in r["pending"]]
        outcome.text = "\n".join(lines)
    elif outcome.text is None and "requests" in r:
        exact = "n/a" if r["exact_agreement"] is None else f"{r['exact_agreement']:.2f}"
        outcome.text = (f"tone: {r['rated']} of {r['documents']} documents scored in {r['batches']} batches; "
                        f"{r['failed_batches']} failed; exact agreement {exact} over {r['rated_by_three']} "
                        "documents scored by three raters")
    return outcome


def _configure_tone(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--plan", action="store_true", default=False,
                        help="show the planned model requests and estimated input tokens; make no call")
    parser.add_argument("--approve-model-calls", action="store_true", default=False,
                        help="allow the planned calls to a paid model provider")
    parser.add_argument("--only-unrated", action="store_true", default=False,
                        help="rate only documents with no tone yet")


register(Command(name="tone", help="score the tone of each document's headline and summary with three raters",
                 configure=_configure_tone, handler=_tone_handler))


__all__ = ["MISSING_SCORE", "RATERS", "ToneAgreement", "ToneItem", "ToneResult", "ValidationError", "aggregate",
           "agreement", "plan_requests", "rater_order", "tone_batches", "tone_items", "tone_plan", "tone_request",
           "tone_stage", "validate_tone_response"]
