"""Claim finding: subject sentences grouped locally, groups named by a model, and the ``claims`` subcommand
(Requirements 4.10, 21.6, 23.1-23.10).

1. Every sentence of a counted document that mentions the subject's name or an
   alias (word-bounded, case-insensitive) is a subject sentence; sentence 0 is
   the headline. No whole article goes to a model (Requirement 23.1). Each
   subject sentence is stored as a Sentence node with its 256-value embedding
   and its group, linked from its document by HAS_SENTENCE.
2. Subject sentences are grouped without a model: in order of
   (published_at, document id, sentence index), each joins the group whose
   leader is most similar to it (cosine of ``HashedEmbedder`` vectors, at
   least the threshold, ties to the smaller group id), or leads a new group.
   Groups are saved in ``model/claims/groups.json``; a later generation
   extends them, so existing groups keep their id, leader and claim.
3. Groups with no name yet that span two or more documents are sent to the
   model (new groups, and groups whose naming failed on an earlier run), a few
   groups per request, with only
   their group id and up to ``samples_per_group`` sample sentences from
   distinct documents (Requirement 21.6). Each answer is checked; an invalid
   answer is retried once, and a second failure leaves those groups unnamed
   and the stage ends PARTIAL; the next claims run sends them again.
4. A group named as a claim gets the claim key ``c-<sha256(normalised
   label)[:12]>``; groups with the same normalised label are one claim. Claims
   and one CARRIES relationship per (document, claim) are merged into the
   graph, then each claim's first date and document count are set from its
   counted carriers. The same answers give the same graph.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tracehound.analyse.embed import Embedder, HashedEmbedder, cosine
from tracehound.cli import Command, CommandResult, Context, register
from tracehound.collect.excerpts import clip
from tracehound.config import Subject
from tracehound.errors import ExitCode
from tracehound.graph.interface import GraphStore
from tracehound.model.delimit import delimit, load_prompt

STAGE = "claims"
GROUPS_FILE = Path("model") / "claims" / "groups.json"
SENTENCE_CHARS = 400
DEFAULT_THRESHOLD = 0.6
MAX_LABEL_WORDS = 12
QUOTE_WORDS = 25
BANNED_WORDS = ("campaign", "smear", "coordinated", "hit piece", "propaganda", "misinformation", "agenda", "bias")
_BANNED = re.compile(r"(?<!\w)(?:" + "|".join(r"\s+".join(map(re.escape, w.split())) for w in BANNED_WORDS)
                     + r")(?!\w)", re.IGNORECASE)
_PUNCT = re.compile(r"[^\w\s]")
_LAST = "9999"

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["claims"],
    "properties": {"claims": {"type": "array", "items": {
        "type": "object",
        "required": ["group_id", "is_claim", "label"],
        "properties": {"group_id": {"type": "string"}, "is_claim": {"type": "boolean"},
                       "label": {"type": "string"}},
    }}},
}


class ValidationError(ValueError):
    """A model answer that does not meet the claims answer rules."""


# ---------------------------------------------------------------------------
# Subject sentences
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClaimDocument:
    """What claim finding needs of one document: its id, dates, whether it is counted and its sentences."""

    id: str
    published_at: str | None
    date: str | None
    counted: bool
    sentences: tuple[str, ...]


@dataclass(frozen=True)
class SubjectSentence:
    """One sentence that mentions the subject; ``text`` is clipped to 400 characters."""

    doc_id: str
    index: int
    text: str
    published_at: str | None

    @property
    def key(self) -> tuple[str, int]:
        return (self.doc_id, self.index)

    def order(self) -> tuple[str, str, int]:
        return (self.published_at or _LAST, self.doc_id, self.index)

    def as_dict(self) -> dict[str, Any]:
        return {"doc_id": self.doc_id, "index": self.index, "text": self.text, "published_at": self.published_at}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SubjectSentence:
        return cls(str(data["doc_id"]), int(data["index"]), str(data["text"]), data.get("published_at"))


def _timestamp(doc: Any) -> str | None:
    published = getattr(doc, "published_at", None)
    if published:
        return published
    date = getattr(doc, "date", None)
    return f"{date}T00:00:00Z" if date else None


def subject_sentences(docs: Iterable[ClaimDocument], subject: Subject) -> list[SubjectSentence]:
    """The sentences of counted documents that mention the subject's name or an alias (Requirement 23.1).

    Mentions are word-bounded and case-insensitive. A sentence's time is its
    document's ``published_at``, or the start of its date when only the date is known.
    """
    patterns = subject.patterns()
    out: list[SubjectSentence] = []
    for doc in docs:
        if not doc.counted:
            continue
        stamp = _timestamp(doc)
        for index, text in enumerate(doc.sentences):
            if text and any(p.search(text) for p in patterns):
                out.append(SubjectSentence(doc.id, index, text[:SENTENCE_CHARS], stamp))
    return sorted(out, key=SubjectSentence.order)


# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SentenceGroup:
    """Similar subject sentences: the first one is the leader; ``claim_key`` is set once the group is named a claim.

    ``label`` is the model's label once the group has been named (empty for a
    group the model said states no claim); ``None`` means not named yet.
    """

    group_id: str
    leader: SubjectSentence
    members: tuple[SubjectSentence, ...]
    claim_key: str | None = None
    label: str | None = None

    @property
    def documents(self) -> frozenset[str]:
        return frozenset(s.doc_id for s in self.members)

    def as_dict(self) -> dict[str, Any]:
        return {"group_id": self.group_id, "leader": self.leader.as_dict(),
                "members": [s.as_dict() for s in self.members], "claim_key": self.claim_key, "label": self.label}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SentenceGroup:
        members = tuple(SubjectSentence.from_dict(m) for m in data.get("members") or ())
        return cls(str(data["group_id"]), SubjectSentence.from_dict(data["leader"]),
                   tuple(sorted(members, key=SubjectSentence.order)), data.get("claim_key"), data.get("label"))


@dataclass(frozen=True)
class GroupUpdate:
    """Groups after an extension: all of them (by id), those that gained members, and those to name."""

    groups: tuple[SentenceGroup, ...]
    touched: tuple[SentenceGroup, ...]
    to_name: tuple[SentenceGroup, ...]


def group_id_for(text: str, taken: set[str], sentence: SubjectSentence) -> str:
    """``g-<sha256(leader text)[:12]>``; a leader text already used (texts without words) also hashes its position."""
    gid = "g-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    if gid in taken:
        seed = f"{text}\n{sentence.doc_id}\n{sentence.index}"
        gid = "g-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
    return gid


def extend_groups(groups: Sequence[SentenceGroup], new: Iterable[SubjectSentence], embedder: Embedder,
                  threshold: float = DEFAULT_THRESHOLD) -> GroupUpdate:
    """Add ``new`` sentences to ``groups`` (Requirements 23.2-23.4).

    Sentences already in a group are ignored. The rest are taken in order of
    (published_at or "9999", document id, index); each joins the group whose
    leader it is most similar to, when that similarity is at least
    ``threshold`` (ties go to the smaller group id), or else leads a new
    group. Existing groups keep their id, leader, claim key and label.
    ``to_name`` holds the touched groups with no name yet that span at least
    two documents.
    """
    known = {s.key for g in groups for s in g.members}
    fresh: dict[tuple[str, int], SubjectSentence] = {}
    for s in new:
        if s.key not in known:
            fresh.setdefault(s.key, s)
    ordered = sorted(fresh.values(), key=SubjectSentence.order)

    work = sorted(groups, key=lambda g: g.group_id)
    ids = [g.group_id for g in work]
    leaders = [g.leader for g in work]
    members = [list(g.members) for g in work]
    leader_vecs = embedder.embed([s.text for s in leaders])
    touched: set[int] = set()
    for sentence, vec in zip(ordered, embedder.embed([s.text for s in ordered])):
        best, best_sim = None, None
        for i, leader_vec in enumerate(leader_vecs):
            sim = cosine(vec, leader_vec)
            if sim >= threshold and (best is None or sim > best_sim
                                     or (sim == best_sim and ids[i] < ids[best])):
                best, best_sim = i, sim
        if best is None:
            ids.append(group_id_for(sentence.text, set(ids), sentence))
            leaders.append(sentence)
            members.append([sentence])
            leader_vecs.append(vec)
            touched.add(len(ids) - 1)
        else:
            members[best].append(sentence)
            touched.add(best)

    result: list[SentenceGroup] = []
    touched_groups: list[SentenceGroup] = []
    for i, gid in enumerate(ids):
        old = work[i] if i < len(work) else None
        group = SentenceGroup(gid, leaders[i], tuple(sorted(members[i], key=SubjectSentence.order)),
                              old.claim_key if old else None, old.label if old else None)
        result.append(group)
        if i in touched:
            touched_groups.append(group)
    result.sort(key=lambda g: g.group_id)
    touched_groups.sort(key=lambda g: g.group_id)
    to_name = tuple(g for g in touched_groups if g.claim_key is None and g.label is None and len(g.documents) >= 2)
    return GroupUpdate(tuple(result), tuple(touched_groups), to_name)


def group_sentences(sentences: Iterable[SubjectSentence], embedder: Embedder,
                    threshold: float = DEFAULT_THRESHOLD) -> GroupUpdate:
    """Group sentences from scratch; the result does not depend on the order of ``sentences`` (Requirement 23.2)."""
    return extend_groups([], sorted(sentences, key=SubjectSentence.order), embedder, threshold)


def load_groups(run_dir: Path) -> list[SentenceGroup]:
    """The groups saved in ``model/claims/groups.json``, or none when the file does not exist."""
    path = Path(run_dir) / GROUPS_FILE
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [SentenceGroup.from_dict(g) for g in data.get("groups") or ()]


def save_groups(run_dir: Path, groups: Iterable[SentenceGroup], threshold: float = DEFAULT_THRESHOLD) -> None:
    """Write the groups to ``model/claims/groups.json``, sorted by id, with sorted keys."""
    path = Path(run_dir) / GROUPS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"threshold": threshold, "groups": [g.as_dict() for g in sorted(groups, key=lambda g: g.group_id)]}
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Model requests and answers
# ---------------------------------------------------------------------------


def sample_for_model(group: SentenceGroup, k: int) -> list[str]:
    """Up to ``k`` member sentences from distinct documents, earliest first (Requirement 23.5)."""
    seen: set[str] = set()
    out: list[str] = []
    for s in sorted(group.members, key=SubjectSentence.order):
        if s.doc_id in seen:
            continue
        seen.add(s.doc_id)
        out.append(s.text)
        if len(out) >= k:
            break
    return out


def build_requests(groups: Sequence[SentenceGroup], subject: Subject, generation: int, *,
                   groups_per_call: int, samples_per_group: int) -> list[Any]:
    """One request per ``groups_per_call`` groups (ordered by id), ``claims-g<gen>-<call>-h<content hash>``.

    Only group ids and sample sentences go inside the quoted block (Requirement 21.6).
    """
    from tracehound.model.provider import ModelRequest, content_hash  # noqa: PLC0415

    system = load_prompt("claims.system")
    template = load_prompt("claims.user").rstrip("\n")
    ordered = sorted(groups, key=lambda g: g.group_id)
    size = max(1, groups_per_call)
    requests = []
    for call, start in enumerate(range(0, len(ordered), size), start=1):
        items = [{"group_id": g.group_id, "sentences": sample_for_model(g, samples_per_group)}
                 for g in ordered[start:start + size]]
        user = template.format(subject=subject.name, block=delimit(items))
        requests.append(ModelRequest(request_id=f"claims-g{generation:04d}-{call:04d}-h{content_hash(user)}",
                                     stage=STAGE, system=system, user=user, response_schema=RESPONSE_SCHEMA))
    return requests


@dataclass(frozen=True)
class ClaimAnswer:
    group_id: str
    is_claim: bool
    label: str


def validate_claims_response(raw: str, group_ids: Iterable[str]) -> dict[str, ClaimAnswer]:
    """Check one answer and return it by group id (Requirements 23.6, 23.7).

    The answer is ``{"claims": [{"group_id", "is_claim", "label"}]}`` with
    every requested group id exactly once and no other; ``is_claim`` a bool;
    ``label`` a string of at most 12 words, empty when ``is_claim`` is false
    and non-empty when true, using none of the banned words. Anything else
    raises ``ValidationError``.
    """
    wanted = set(group_ids)
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"answer is not JSON: {exc}") from None
    items = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValidationError('answer has no "claims" list')
    out: dict[str, ClaimAnswer] = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValidationError("a claims entry is not an object")
        gid, is_claim, label = item.get("group_id"), item.get("is_claim"), item.get("label")
        if not isinstance(gid, str) or gid not in wanted:
            raise ValidationError(f"group id {gid!r} was not requested")
        if gid in out:
            raise ValidationError(f"group id {gid} appears more than once")
        if not isinstance(is_claim, bool):
            raise ValidationError(f"group {gid}: is_claim must be true or false")
        if not isinstance(label, str):
            raise ValidationError(f"group {gid}: label must be a string")
        label = " ".join(label.split())
        if len(label.split()) > MAX_LABEL_WORDS:
            raise ValidationError(f"group {gid}: label has more than {MAX_LABEL_WORDS} words")
        if is_claim and not label:
            raise ValidationError(f"group {gid}: a claim needs a label")
        if not is_claim and label:
            raise ValidationError(f"group {gid}: label must be empty when is_claim is false")
        banned = _BANNED.search(label)
        if banned:
            raise ValidationError(f"group {gid}: label uses the word {banned.group(0)!r}")
        out[gid] = ClaimAnswer(gid, is_claim, label)
    missing = sorted(wanted - set(out))
    if missing:
        raise ValidationError("answer lacks group ids " + ", ".join(missing))
    return out


def normalise_label(label: str) -> str:
    """Lowercase, punctuation removed, whitespace runs collapsed."""
    return " ".join(_PUNCT.sub("", label.lower()).split())


def claim_key(label: str) -> str:
    """``c-<sha256(normalised label)[:12]>``; labels that normalise alike give one claim (Requirement 23.8)."""
    return "c-" + hashlib.sha256(normalise_label(label).encode("utf-8")).hexdigest()[:12]


def apply_answers(groups: Iterable[SentenceGroup], answers: Mapping[str, ClaimAnswer]) -> list[SentenceGroup]:
    """The groups with each answered group's label and, for a claim, its claim key."""
    out = []
    for g in groups:
        answer = answers.get(g.group_id)
        if answer is not None:
            g = dataclasses.replace(g, label=answer.label,
                                    claim_key=claim_key(answer.label) if answer.is_claim else None)
        out.append(g)
    return out


# ---------------------------------------------------------------------------
# Graph rows
# ---------------------------------------------------------------------------


def claim_rows(groups: Iterable[SentenceGroup], generation: int, *, quote_words: int = QUOTE_WORDS,
               quotes: bool = True) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The Claim rows and the CARRIES rows of the named groups, in a fixed order.

    A claim's label is that of its group with the earliest leader. Each
    document holds one quote at most: the earliest of its carrying sentences,
    clipped to ``quote_words`` words, on the CARRIES relationship of the
    claim it carries; the others get none (Requirements 13.1, 23.9).
    """
    named = sorted((g for g in groups if g.claim_key), key=lambda g: (g.leader.order(), g.group_id))
    claims: dict[str, dict[str, Any]] = {}
    carried: dict[tuple[str, str], dict[int, str]] = defaultdict(dict)
    for g in named:
        row = claims.setdefault(g.claim_key, {"key": g.claim_key, "label": g.label, "groups": [],
                                              "generation": generation})
        row["groups"].append(g.group_id)
        for s in g.members:
            carried[(s.doc_id, g.claim_key)][s.index] = s.text
    for row in claims.values():
        row["groups"].sort()
    first: dict[str, tuple[int, str]] = {}
    for (doc, key), sentences in carried.items():
        index = min(sentences)
        if doc not in first or (index, key) < first[doc]:
            first[doc] = (index, key)
    carries = []
    for (doc, key), sentences in sorted(carried.items()):
        index = min(sentences)
        quote = [clip(sentences[index], quote_words)] if quotes and first[doc] == (index, key) else []
        carries.append({"doc_id": doc, "claim_key": key, "sentence_indexes": sorted(sentences), "quotes": quote})
    return [claims[k] for k in sorted(claims)], carries


def sentence_key(doc_id: str, index: int) -> str:
    """The key of a Sentence node: ``<document id>:<sentence index>``."""
    return f"{doc_id}:{index}"


def sentence_rows(sentences: Iterable[SubjectSentence], embedder: Embedder | None = None) -> list[dict[str, Any]]:
    """One Sentence row per subject sentence, ordered by key, with its 256-value ``HashedEmbedder`` vector."""
    ordered = sorted({s.key: s for s in sentences}.values(), key=lambda s: sentence_key(*s.key))
    vectors = (embedder or HashedEmbedder()).embed([s.text for s in ordered])
    return [{"key": sentence_key(s.doc_id, s.index), "doc_id": s.doc_id, "index": s.index, "text": s.text,
             "published_at": s.published_at, "embedding": list(v)} for s, v in zip(ordered, vectors)]


def sentence_group_rows(groups: Iterable[SentenceGroup]) -> list[dict[str, Any]]:
    """One row per grouped sentence, ordered by key: its group id and whether it leads the group."""
    rows = [{"key": sentence_key(s.doc_id, s.index), "group_id": g.group_id, "leader": s.key == g.leader.key}
            for g in groups for s in g.members]
    return sorted(rows, key=lambda r: r["key"])


def write_sentences(store: GraphStore, sentences: Iterable[SubjectSentence],
                    groups: Iterable[SentenceGroup]) -> int:
    """Merge the subject sentences as Sentence nodes and set their groups in one transaction; returns the count."""
    rows = sentence_rows(sentences)
    with store.transaction():
        store.write("upsert_sentences", rows)
        store.write("set_sentence_groups", sentence_group_rows(groups))
    return len(rows)


def write_claims(store: GraphStore, groups: Iterable[SentenceGroup], generation: int, *,
                 quote_words: int = QUOTE_WORDS, quotes: bool = True) -> tuple[int, int]:
    """Merge the claims and CARRIES relationships and set claim stats in one transaction; returns the counts."""
    claims, carries = claim_rows(groups, generation, quote_words=quote_words, quotes=quotes)
    with store.transaction():
        store.write("upsert_claims", claims)
        store.write("upsert_carries", carries)
        store.run("set_claim_stats")
    return len(claims), len(carries)


# ---------------------------------------------------------------------------
# The stage
# ---------------------------------------------------------------------------


def claim_documents(store: GraphStore, run_dir: Path) -> list[ClaimDocument]:
    """The counted documents of the graph with their sentences from ``collect/extracted.jsonl``."""
    from tracehound.analyse.cite_stage import kept_documents  # noqa: PLC0415

    rows = {r["id"]: r for r in store.read("counted_documents")}
    out = []
    for doc in kept_documents(run_dir, set(rows)):
        row = rows[doc.id]
        out.append(ClaimDocument(doc.id, row.get("published_at") or doc.published_at, row.get("date") or doc.date,
                                 True, tuple(doc.sentences)))
    return out


@dataclass
class Prepared:
    sentences: list[SubjectSentence]
    update: GroupUpdate
    requests: list[Any]


def unnamed_to_send(groups: Iterable[SentenceGroup]) -> tuple[SentenceGroup, ...]:
    """Every group with no name yet that spans at least two documents, by id.

    This holds the groups touched by new sentences and also those whose
    naming failed or was not answered on an earlier run, so they are sent again.
    """
    return tuple(sorted((g for g in groups if g.claim_key is None and g.label is None and len(g.documents) >= 2),
                        key=lambda g: g.group_id))


def prepare(config: Any, store: GraphStore, run_dir: Path, generation: int,
            embedder: Embedder | None = None, threshold: float = DEFAULT_THRESHOLD) -> Prepared:
    """Subject sentences, the extended groups and the requests that would name them. Writes nothing."""
    sentences = subject_sentences(claim_documents(store, run_dir), config.subject)
    update = extend_groups(load_groups(run_dir), sentences, embedder or HashedEmbedder(), threshold)
    update = dataclasses.replace(update, to_name=unnamed_to_send(update.groups))
    requests = build_requests(update.to_name, config.subject, generation,
                              groups_per_call=config.model.claim_groups_per_call,
                              samples_per_group=config.model.samples_per_group)
    return Prepared(sentences, update, requests)


def _group_ids(request: Any) -> list[str]:
    from tracehound.model.provider import quoted_items  # noqa: PLC0415

    return [str(item.get("group_id")) for item in quoted_items(request.user)]


def ask(provider: Any, log: Any, request: Any) -> dict[str, ClaimAnswer] | None:
    """One request with one retry after an invalid answer or a failed call; ``None`` when both fail.

    Every attempt is logged with its prompt and input. ``AwaitingResponse``
    from the agent provider is passed on.
    """
    from tracehound.model.provider import ModelCallError  # noqa: PLC0415

    group_ids = _group_ids(request)
    for attempt in (1, 2):
        current = request if attempt == 1 else dataclasses.replace(request, attempt=2)
        try:
            response = provider.complete(current)
        except ModelCallError as exc:
            if attempt == 2:
                log.failed(current, exc.message)
                return None
            log.error(current, exc.message)
            continue
        log.record(current, response)
        try:
            answers = validate_claims_response(response.raw_text, group_ids)
        except ValidationError as exc:
            if attempt == 2:
                log.failed(current, str(exc))
                return None
            log.invalid(current, str(exc))
            continue
        log.parsed(current, {"claims": [dataclasses.asdict(answers[g]) for g in sorted(answers)]})
        return answers
    return None


def find_claims(config: Any, store: GraphStore, run_dir: Path, generation: int, run_id: str, provider: Any, *,
                approved: bool = False, embedder: Embedder | None = None,
                threshold: float = DEFAULT_THRESHOLD) -> tuple[dict[str, Any], ExitCode]:
    """The ``claims`` stage body: group, name, write; returns (result, exit code) (Requirements 23.1-23.10).

    A paid provider without ``approved`` raises ``NotApproved`` before any
    call. When the agent provider still waits for answers, the exit code is
    AWAITING_MODEL and the result lists the pending requests (``request_id``,
    ``prompt`` and ``response`` paths), after every request has been written;
    nothing else changes.
    """
    from tracehound.model.log import CallLog  # noqa: PLC0415
    from tracehound.model.provider import AwaitingResponse, Plan, require_approval  # noqa: PLC0415

    prepared = prepare(config, store, run_dir, generation, embedder, threshold)
    require_approval(provider, Plan.for_requests(prepared.requests), approved=approved, plan_only=False)
    log = CallLog(run_dir, generation)
    answers: dict[str, ClaimAnswer] = {}
    pending: list[AwaitingResponse] = []
    failed = 0
    for request in prepared.requests:
        try:
            got = ask(provider, log, request)
        except AwaitingResponse as waiting:
            pending.append(waiting)
            continue
        if got is None:
            failed += 1
        else:
            answers.update(got)
    if pending:
        # Nothing is written to the graph or the groups file until every request is answered.
        listed = [{"request_id": p.request_id, "prompt": Path(p.prompt_path).as_posix(),
                   "response": Path(p.response_path).as_posix()} for p in pending]
        result = {"sentences": len(prepared.sentences), "groups": len(prepared.update.groups),
                  "requests": len(prepared.requests), "pending": listed}
        return result, ExitCode.AWAITING_MODEL

    groups = apply_answers(prepared.update.groups, answers)
    save_groups(run_dir, groups, threshold)
    write_sentences(store, prepared.sentences, groups)
    excerpts = config.excerpts
    claims, carries = write_claims(store, groups, generation, quote_words=min(QUOTE_WORDS, excerpts.max_words),
                                   quotes=excerpts.max_per_document >= 2)
    # Unnamed: every group with no name, including single-document groups, which are never sent to the model.
    unnamed = sum(1 for g in groups if g.label is None)
    props: dict[str, Any] = {"claims_unnamed_groups": unnamed}
    if prepared.requests:
        props |= log.usage()
        props["claims_failed_batches"] = failed
    store.run("upsert_run", {"id": run_id, "props": props})
    result = {
        "sentences": len(prepared.sentences),
        "groups": len(groups),
        "requests": len(prepared.requests),
        "groups_named": len(answers),
        "claims": claims,
        "carries": carries,
        "unnamed_groups": unnamed,
        "failed_batches": failed,
    }
    return result, ExitCode.PARTIAL if failed else ExitCode.OK


def plan_claims(config: Any, run_dir: Path) -> dict[str, Any]:
    """The requests ``claims`` would make, from a read-only open of the graph; writes nothing, calls nothing."""
    from tracehound.graph.interface import open_store  # noqa: PLC0415
    from tracehound.model.provider import Plan  # noqa: PLC0415
    from tracehound.runs import graph_path  # noqa: PLC0415

    store = open_store(graph_path(run_dir), read_only=True)
    try:
        run = store.read("run_info")
        generation = int(run[0]["generation"]) if run else 1
        prepared = prepare(config, store, run_dir, generation)
    finally:
        store.close()
    plan = Plan.for_requests(prepared.requests)
    return {"plan": {"requests": plan.requests, "input_tokens": plan.input_tokens},
            "sentences": len(prepared.sentences), "groups": len(prepared.update.groups),
            "groups_to_name": len(prepared.update.to_name), "generation": generation}


def _check_plan_order(run_dir: Path) -> None:
    from tracehound.errors import UsageError  # noqa: PLC0415
    from tracehound.runs import graph_path, missing_prerequisite, read_manifest  # noqa: PLC0415

    manifest = read_manifest(run_dir)
    if not graph_path(run_dir).is_file():
        raise UsageError(f"run {run_dir.name!r} has no graph file; run init first", code="usage.run", field="run")
    numbers = [int(g) for g in manifest.get("generations", {}) if str(g).isdigit()]
    generation = max(numbers) if numbers else 1
    missing = missing_prerequisite(manifest, generation, STAGE)
    if missing is not None:
        raise UsageError(f"stage {STAGE} needs stage {missing} to finish first in generation {generation}; "
                         f"run {missing} first", code="usage.stage_order", field=missing)


def _claims_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound claims <run> [--plan] [--approve-model-calls]`` (Requirements 4.10, 23.1-23.10)."""
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.config import load_run_config  # noqa: PLC0415
    from tracehound.model.provider import make_provider  # noqa: PLC0415
    from tracehound.runs import CONFIG_NAME, StageOutcome, check_run_name, read_manifest, run_stage  # noqa: PLC0415

    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    config = load_run_config(run_dir / CONFIG_NAME)
    adapter = get_adapter(config.adapter)

    if args.plan_only:
        # The plan is read without opening the graph for writing, so nothing is recorded.
        _check_plan_order(run_dir)
        result = {"stage": STAGE, "skipped": False} | plan_claims(config, run_dir)
        p = result["plan"]
        return CommandResult(result=result, run=run_dir.name, generation=result.pop("generation"),
                             text=f"claims plan: {p['requests']} model requests, about {p['input_tokens']} "
                                  f"input tokens, for {result['groups_to_name']} groups")

    chosen = make_provider(config.model, run_dir)

    def body(sctx: Any) -> Any:
        result, code = find_claims(config, sctx.store, run_dir, sctx.generation, sctx.run_id, chosen,
                                   approved=args.approve_model_calls)
        if code == ExitCode.AWAITING_MODEL:
            warnings = [f"{len(result['pending'])} claims model requests await answers from the agent"]
        elif result["failed_batches"]:
            warnings = [f"{result['failed_batches']} claims model batches failed; their groups stay unnamed"]
        else:
            warnings = []
        return StageOutcome(result=result, exit_code=code, warnings=warnings)

    outcome = run_stage(STAGE, run_dir, adapter, body)
    if outcome.text is None and "pending" in outcome.result:
        pending = outcome.result["pending"]
        lines = [f"claims: {len(pending)} requests await answers; write each response.txt and run claims again"]
        lines += [f"  {p['request_id']}: {p['prompt']}" for p in pending]
        outcome.text = "\n".join(lines)
    elif outcome.text is None and "claims" in outcome.result:
        r = outcome.result
        outcome.text = (f"claims: {r['claims']} claims carried {r['carries']} times, from {r['sentences']} subject "
                        f"sentences in {r['groups']} groups; {r['requests']} model requests, "
                        f"{r['unnamed_groups']} groups unnamed")
    return outcome


def _configure_claims(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--plan", "--plan-only", dest="plan_only", action="store_true", default=False,
                        help="show the model requests the stage would make, without making them")
    parser.add_argument("--approve-model-calls", action="store_true", default=False,
                        help="allow calls to a paid model provider")


register(Command(name="claims", help="group subject sentences and name the claims they make",
                 configure=_configure_claims, handler=_claims_handler))


__all__ = [
    "BANNED_WORDS", "GROUPS_FILE", "ClaimAnswer", "ClaimDocument", "GroupUpdate", "SentenceGroup", "SubjectSentence",
    "ValidationError", "apply_answers", "build_requests", "claim_key", "claim_rows", "extend_groups", "find_claims",
    "group_sentences", "load_groups", "normalise_label", "plan_claims", "sample_for_model", "save_groups",
    "subject_sentences", "validate_claims_response", "write_claims",
]
