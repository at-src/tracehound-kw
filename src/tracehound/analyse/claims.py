"""Claim finding: subject sentences grouped locally, groups named by a model, and the ``claims`` subcommand
(Requirements 4.10, 21.6, 23.1-23.10).

1. Every sentence of a counted document that mentions the subject's name or an
   alias (word-bounded, case-insensitive) is a subject sentence; sentence 0 is
   the headline. No whole article goes to a model (Requirement 23.1). Each
   subject sentence is stored whole as a Sentence node with the 256-value
   embedding of its first 400 characters, linked from its document by
   HAS_SENTENCE.
2. Subject sentences are grouped without a model, through the graph's vector
   index: in order of (published_at, document id, sentence index), each joins
   the group whose leader is most similar to it (exact cosine of the stored
   FLOAT32 embeddings, at least the threshold, ties to the earliest-created
   leader), or leads a new group. ``extend_groups`` is the same rule as a
   Python loop, kept as the reference for tests.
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
5. With ``[claims] merge`` on (the default), once every group is named and two
   or more claims exist, one more request lists every claim (key, label,
   counted documents) and asks which state the same thing (spec
   more-adapters, Requirement 12). Merged claims' CARRIES move to the kept
   claim, merged Claim nodes are removed, their groups point at the kept key,
   and the merges are kept in ``model/claims/merges.json`` with the claim keys
   already reviewed, so a rerun asks nothing new. A twice-invalid answer
   leaves the claims unmerged and counts as a failed claims batch.
"""

from __future__ import annotations

import argparse
import array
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
from tracehound.config import Subject
from tracehound.errors import ExitCode
from tracehound.graph.interface import GraphStore
from tracehound.model.delimit import delimit, load_prompt

STAGE = "claims"
GROUPS_FILE = Path("model") / "claims" / "groups.json"
SENTENCE_CHARS = 400
DEFAULT_THRESHOLD = 0.6
# Relate 1.3's vector index search is exact (docs/reviews/relate-checks.md, rows 47-49), so a window of the
# K_ALL nearest leaders holds every leader within reach unless it fills up, in which case grouping reads
# every leader. Up to K_ALL leaders, one search covers all of them.
K_ALL = 4096
CANDIDATE_MARGIN = 0.05
MAX_LABEL_WORDS = 12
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


MERGES_FILE = Path("model") / "claims" / "merges.json"
MERGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["merge"],
    "properties": {"merge": {"type": "array", "items": {
        "type": "object",
        "required": ["keep", "keys"],
        "properties": {"keep": {"type": "string"}, "keys": {"type": "array", "items": {"type": "string"}}},
    }}},
}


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
    """One sentence that mentions the subject, as extracted; ``clipped`` is its first 400 characters.

    The whole ``text`` is stored on the Sentence node and in CARRIES quotes; the
    clipped text is what is embedded, hashed into a group id and sent to the model.
    """

    doc_id: str
    index: int
    text: str
    published_at: str | None

    @property
    def key(self) -> tuple[str, int]:
        return (self.doc_id, self.index)

    @property
    def clipped(self) -> str:
        return self.text[:SENTENCE_CHARS]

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
                out.append(SubjectSentence(doc.id, index, text, stamp))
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


def _fresh(groups: Sequence[SentenceGroup], new: Iterable[SubjectSentence]) -> list[SubjectSentence]:
    """The sentences of ``new`` not already in a group, once each, in processing order."""
    known = {s.key for g in groups for s in g.members}
    fresh: dict[tuple[str, int], SubjectSentence] = {}
    for s in new:
        if s.key not in known:
            fresh.setdefault(s.key, s)
    return sorted(fresh.values(), key=SubjectSentence.order)


def _creation_order(groups: Sequence[SentenceGroup]) -> list[SentenceGroup]:
    """Existing groups in creation order: by their leader's (published_at or "9999", document id, index)."""
    return sorted(groups, key=lambda g: (g.leader.order(), g.group_id))


def _update(work: Sequence[SentenceGroup], ids: Sequence[str], leaders: Sequence[SubjectSentence],
            members: Sequence[Sequence[SubjectSentence]], touched: set[int]) -> GroupUpdate:
    """The ``GroupUpdate`` for groups ``ids`` (existing ``work`` first, then new ones), sorted by group id."""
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


def extend_groups(groups: Sequence[SentenceGroup], new: Iterable[SubjectSentence], embedder: Embedder,
                  threshold: float = DEFAULT_THRESHOLD) -> GroupUpdate:
    """Reference grouping by a cosine loop in Python, used in tests (Requirements 23.2-23.4).

    Sentences already in a group are ignored. The rest are taken in order of
    (published_at or "9999", document id, index); each joins the group whose
    leader it is most similar to, when that similarity is at least
    ``threshold`` (ties go to the earliest-created leader: existing groups in
    their leaders' order, then new groups as they are created), or else leads
    a new group. Similarity is the cosine of the embeddings of the clipped
    texts. Existing groups keep their id, leader, claim key and label.
    ``to_name`` holds the touched groups with no name yet that span at least
    two documents. ``extend_groups_indexed`` is the production path and gives
    the same groups.
    """
    ordered = _fresh(groups, new)
    work = _creation_order(groups)
    ids = [g.group_id for g in work]
    leaders = [g.leader for g in work]
    members = [list(g.members) for g in work]
    leader_vecs = embedder.embed([s.clipped for s in leaders])
    touched: set[int] = set()
    for sentence, vec in zip(ordered, embedder.embed([s.clipped for s in ordered])):
        best, best_sim = None, None
        for i, leader_vec in enumerate(leader_vecs):
            sim = cosine(vec, leader_vec)
            if sim >= threshold and (best is None or sim > best_sim):
                best, best_sim = i, sim
        if best is None:
            ids.append(group_id_for(sentence.clipped, set(ids), sentence))
            leaders.append(sentence)
            members.append([sentence])
            leader_vecs.append(vec)
            touched.add(len(ids) - 1)
        else:
            members[best].append(sentence)
            touched.add(best)
    return _update(work, ids, leaders, members, touched)


def float32(vector: Sequence[float]) -> list[float]:
    """``vector`` rounded to FLOAT32, the values Relate stores for ``vector(..., FLOAT32)``."""
    return list(array.array("f", vector))


def _leader_rows(store: GraphStore, vector: list[float], leaders: int, k_max: int,
                 threshold: float) -> list[dict[str, Any]]:
    """Leader rows to decide on exactly: index candidates down to ``threshold - CANDIDATE_MARGIN``.

    The vector index search is exact and filters on ``leader`` before its
    LIMIT; ``leader_candidates`` drops the leaders below the floor in the
    graph, so only kept leaders' embeddings are returned. When every one of
    the ``k`` searched leaders is kept while more leaders exist, a leader
    outside the window might still reach the threshold, so every leader is
    read instead.
    """
    k = min(leaders, k_max)
    if k < 1:
        return []
    # The index's cosine score is (1 + cosine) / 2.
    floor = (1.0 + threshold - CANDIDATE_MARGIN) / 2.0
    kept = store.read("leader_candidates", {"vector": vector, "k": k, "floor": floor})
    if len(kept) == k and leaders > k:
        return store.read("leader_embeddings")
    return kept


def extend_groups_indexed(store: GraphStore, groups: Sequence[SentenceGroup], new: Iterable[SubjectSentence],
                          embedder: Embedder, threshold: float = DEFAULT_THRESHOLD, *,
                          k_max: int = K_ALL) -> GroupUpdate:
    """Add ``new`` sentences to ``groups`` through the graph's vector index (Requirements 23.2-23.4, 49.3-49.6).

    The rules and the result are those of ``extend_groups``. Every grouped and
    new sentence is first merged as a Sentence node with its FLOAT32
    embedding, and the existing groups' ids and leader flags are set. Then, in
    processing order, each new sentence asks ``leader_candidates`` for the
    nearest leaders (``k`` is the number of leaders, at most ``k_max``), and
    membership, the threshold and ties are decided on the exact cosine of the
    stored FLOAT32 embeddings. A new leader is marked in the graph at once, so
    the next search finds it; members' group ids are set at the end. Callers
    run this inside one store transaction; leaders the graph holds for groups
    not in ``groups`` are skipped.
    """
    ordered = _fresh(groups, new)
    work = _creation_order(groups)
    ids = [g.group_id for g in work]
    leaders = [g.leader for g in work]
    members = [list(g.members) for g in work]
    rank = {gid: i for i, gid in enumerate(ids)}

    grouped = [s for g in work for s in g.members]
    store.write("upsert_sentences", sentence_rows([*grouped, *ordered], embedder))
    store.write("set_sentence_groups", sentence_group_rows(work))
    count = int(store.read("sentence_count")[0]["leaders"])

    vectors = [float32(v) for v in embedder.embed([s.clipped for s in ordered])]
    touched: set[int] = set()
    for sentence, vec in zip(ordered, vectors):
        best, best_sim = None, None
        for row in _leader_rows(store, vec, count, k_max, threshold):
            i = rank.get(row["group_id"])
            if i is None:
                continue
            sim = cosine(vec, row["embedding"])
            if sim >= threshold and (best is None or sim > best_sim or (sim == best_sim and i < best)):
                best, best_sim = i, sim
        if best is None:
            gid = group_id_for(sentence.clipped, set(ids), sentence)
            rank[gid] = len(ids)
            ids.append(gid)
            leaders.append(sentence)
            members.append([sentence])
            touched.add(len(ids) - 1)
            store.write("set_sentence_groups",
                        [{"key": sentence_key(*sentence.key), "group_id": gid, "leader": True}])
            count += 1
        else:
            members[best].append(sentence)
            touched.add(best)
    update = _update(work, ids, leaders, members, touched)
    store.write("set_sentence_groups", sentence_group_rows(update.touched))
    return update


def group_sentences(sentences: Iterable[SubjectSentence], embedder: Embedder,
                    threshold: float = DEFAULT_THRESHOLD) -> GroupUpdate:
    """Reference grouping from scratch; the result does not depend on the order of ``sentences`` (Requirement 23.2)."""
    return extend_groups([], sorted(sentences, key=SubjectSentence.order), embedder, threshold)


def group_sentences_indexed(store: GraphStore, sentences: Iterable[SubjectSentence], embedder: Embedder,
                            threshold: float = DEFAULT_THRESHOLD, *, k_max: int = K_ALL) -> GroupUpdate:
    """Group sentences from scratch through the vector index; equal to ``group_sentences``."""
    return extend_groups_indexed(store, [], sentences, embedder, threshold, k_max=k_max)


def refresh_texts(groups: Iterable[SentenceGroup], sentences: Iterable[SubjectSentence]) -> list[SentenceGroup]:
    """The groups with each member's text, and its leader's, taken from the current ``sentences`` when present.

    Groups saved before whole sentences were kept hold clipped texts; their
    ids, which hash the clipped leader text, do not change.
    """
    current = {s.key: s for s in sentences}

    def fresh(s: SubjectSentence) -> SubjectSentence:
        now = current.get(s.key)
        return dataclasses.replace(s, text=now.text) if now is not None and now.text != s.text else s

    return [dataclasses.replace(g, leader=fresh(g.leader), members=tuple(fresh(m) for m in g.members))
            for g in groups]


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
        out.append(s.clipped)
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
# Merging claims that state the same thing
# ---------------------------------------------------------------------------


def build_merge_request(rows: Sequence[Mapping[str, Any]], subject: Subject, generation: int) -> Any:
    """One request listing every claim (key, label, counted documents), ``claims-merge-g<gen>-h<content hash>``."""
    from tracehound.model.provider import ModelRequest, content_hash  # noqa: PLC0415

    system = load_prompt("claims_merge.system")
    template = load_prompt("claims_merge.user").rstrip("\n")
    items = [{"key": r["key"], "label": r["label"] or "", "documents": str(int(r["documents"] or 0))}
             for r in sorted(rows, key=lambda r: r["key"])]
    user = template.format(subject=subject.name, block=delimit(items))
    return ModelRequest(request_id=f"claims-merge-g{generation:04d}-h{content_hash(user)}", stage=STAGE,
                        system=system, user=user, response_schema=MERGE_SCHEMA)


def validate_merge_response(raw: str, keys: Iterable[str]) -> list[tuple[str, list[str]]]:
    """Check a merge answer; returns (key to keep, keys merged into it) per set, sets with nothing to merge left out.

    The answer is ``{"merge": [{"keep", "keys"}]}``; ``keys`` may hold ``keep`` or not. Every key must be one
    of ``keys`` and appear in one set at most. Anything else raises ``ValidationError``.
    """
    known = set(keys)
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"answer is not JSON: {exc}") from None
    items = data.get("merge") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValidationError('answer has no "merge" list')
    seen: set[str] = set()
    out: list[tuple[str, list[str]]] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValidationError("a merge entry is not an object")
        keep, members = item.get("keep"), item.get("keys")
        if not isinstance(keep, str) or not isinstance(members, list) or not all(isinstance(k, str) for k in members):
            raise ValidationError('a merge entry needs a "keep" key and a "keys" list of keys')
        group = {keep, *members}
        unknown = sorted(group - known)
        if unknown:
            raise ValidationError("unknown claim keys " + ", ".join(unknown))
        twice = sorted(group & seen)
        if twice:
            raise ValidationError("claim keys in more than one set " + ", ".join(twice))
        seen |= group
        if len(group) > 1:
            out.append((keep, sorted(group - {keep})))
    return out


def load_merges(run_dir: Path) -> dict[str, Any]:
    """``model/claims/merges.json``: the merges made so far and the claim keys already reviewed for merging."""
    path = Path(run_dir) / MERGES_FILE
    if not path.is_file():
        return {"merges": [], "reviewed": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {"merges": list(data.get("merges") or []), "reviewed": list(data.get("reviewed") or [])}


def save_merges(run_dir: Path, data: Mapping[str, Any]) -> None:
    path = Path(run_dir) / MERGES_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def repoint(groups: Iterable[SentenceGroup], merges: Sequence[Mapping[str, Any]]) -> list[SentenceGroup]:
    """The groups with every merged claim key replaced by the key kept, and that claim's label, following chains."""
    target: dict[str, str] = {}
    label: dict[str, str] = {}
    for m in merges:
        label[m["keep"]] = m["keep_label"]
        for merged in m["merged"]:
            target[merged["key"]] = m["keep"]
    out = []
    for g in groups:
        key = g.claim_key
        if key in target:
            seen = set()
            while key in target and key not in seen:
                seen.add(key)
                key = target[key]
            g = dataclasses.replace(g, claim_key=key, label=label.get(key, g.label))
        out.append(g)
    return out


# ---------------------------------------------------------------------------
# Graph rows
# ---------------------------------------------------------------------------


def claim_rows(groups: Iterable[SentenceGroup], generation: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The Claim rows and the CARRIES rows of the named groups, in a fixed order.

    A claim's label is that of its group with the earliest leader. Each
    document holds one quote at most: the earliest of its carrying sentences,
    as extracted and uncut, on the CARRIES relationship of the claim it
    carries; the others get none (Requirement 23.9).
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
        quote = [sentences[index]] if first[doc] == (index, key) else []
        carries.append({"doc_id": doc, "claim_key": key, "sentence_indexes": sorted(sentences), "quotes": quote})
    return [claims[k] for k in sorted(claims)], carries


def sentence_key(doc_id: str, index: int) -> str:
    """The key of a Sentence node: ``<document id>:<sentence index>``."""
    return f"{doc_id}:{index}"


def sentence_rows(sentences: Iterable[SubjectSentence], embedder: Embedder | None = None) -> list[dict[str, Any]]:
    """One Sentence row per subject sentence, ordered by key: its whole text and the 256-value
    ``HashedEmbedder`` vector of its clipped text."""
    ordered = sorted({s.key: s for s in sentences}.values(), key=lambda s: sentence_key(*s.key))
    vectors = (embedder or HashedEmbedder()).embed([s.clipped for s in ordered])
    return [{"key": sentence_key(s.doc_id, s.index), "doc_id": s.doc_id, "index": s.index, "text": s.text,
             "published_at": s.published_at, "embedding": list(v)} for s, v in zip(ordered, vectors)]


def sentence_group_rows(groups: Iterable[SentenceGroup]) -> list[dict[str, Any]]:
    """One row per grouped sentence, ordered by key: its group id and whether it leads the group."""
    rows = [{"key": sentence_key(s.doc_id, s.index), "group_id": g.group_id, "leader": s.key == g.leader.key}
            for g in groups for s in g.members]
    return sorted(rows, key=lambda r: r["key"])


def write_claims(store: GraphStore, groups: Iterable[SentenceGroup], generation: int) -> tuple[int, int]:
    """Merge the claims and CARRIES relationships and set claim stats in one transaction; returns the counts."""
    claims, carries = claim_rows(groups, generation)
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
            embedder: Embedder | None = None, threshold: float = DEFAULT_THRESHOLD,
            docs: Sequence[ClaimDocument] | None = None) -> Prepared:
    """Subject sentences, the extended groups and the requests that would name them.

    Grouping goes through ``extend_groups_indexed``, which writes the Sentence
    nodes and their groups to ``store``; callers run this inside a
    transaction and roll it back when nothing is to be kept. ``docs`` defaults
    to the counted documents of ``store``.
    """
    if docs is None:
        docs = claim_documents(store, run_dir)
    sentences = subject_sentences(docs, config.subject)
    groups = refresh_texts(load_groups(run_dir), sentences)
    update = extend_groups_indexed(store, groups, sentences, embedder or HashedEmbedder(), threshold)
    update = dataclasses.replace(update, to_name=unnamed_to_send(update.groups))
    requests = build_requests(update.to_name, config.subject, generation,
                              groups_per_call=config.model.claim_groups_per_call,
                              samples_per_group=config.model.samples_per_group)
    return Prepared(sentences, update, requests)


class _Pending(Exception):
    """Raised inside the stage's transaction so that it rolls back while model answers are pending."""

    def __init__(self, result: dict[str, Any]) -> None:
        super().__init__("model answers pending")
        self.result = result


def _group_ids(request: Any) -> list[str]:
    from tracehound.model.provider import quoted_items  # noqa: PLC0415

    return [str(item.get("group_id")) for item in quoted_items(request.user)]


def ask(provider: Any, log: Any, request: Any) -> dict[str, ClaimAnswer] | None:
    """One request with one retry after an invalid answer or a failed call; ``None`` when both fail.

    Every attempt is logged with its prompt and input. ``AwaitingResponse``
    from the agent provider is passed on.
    """
    group_ids = _group_ids(request)
    return _ask(provider, log, request, lambda raw: validate_claims_response(raw, group_ids),
                lambda answers: {"claims": [dataclasses.asdict(answers[g]) for g in sorted(answers)]})


def ask_merge(provider: Any, log: Any, request: Any, keys: Iterable[str]) -> list[tuple[str, list[str]]] | None:
    """The merge request, asked like ``ask``: one retry, ``None`` when both attempts fail."""
    known = list(keys)
    return _ask(provider, log, request, lambda raw: validate_merge_response(raw, known),
                lambda sets: {"merge": [{"keep": k, "keys": m} for k, m in sets]})


def _ask(provider: Any, log: Any, request: Any, check: Any, shown: Any) -> Any:
    from tracehound.model.provider import ModelCallError  # noqa: PLC0415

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
            answers = check(response.raw_text)
        except ValidationError as exc:
            if attempt == 2:
                log.failed(current, str(exc))
                return None
            log.invalid(current, str(exc))
            continue
        log.parsed(current, shown(answers))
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

    try:
        # One transaction holds the grouping writes and the claims; it is rolled back while answers are pending.
        with store.transaction():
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
                raise _Pending({"sentences": len(prepared.sentences), "groups": len(prepared.update.groups),
                                "requests": len(prepared.requests), "pending": listed})

            groups = apply_answers(prepared.update.groups, answers)
            merges = load_merges(run_dir)
            # Groups named into a claim merged earlier follow it, so later generations stay merged.
            groups = repoint(groups, merges["merges"])
            claims, carries = write_claims(store, groups, generation)
            merge_asked, merge_failed, merged_away = False, False, 0
            new_merges: dict[str, Any] | None = None
            if getattr(getattr(config, "claims", None), "merge", True) and not failed:
                rows = store.read("claims_for_merge")
                keys = [r["key"] for r in rows]
                if len(rows) >= 2 and not set(keys) <= set(merges["reviewed"]):
                    request = build_merge_request(rows, config.subject, generation)
                    require_approval(provider, Plan.for_requests([request]), approved=approved, plan_only=False)
                    merge_asked = True
                    try:
                        sets = ask_merge(provider, log, request, keys)
                    except AwaitingResponse as p:
                        raise _Pending({"sentences": len(prepared.sentences), "groups": len(prepared.update.groups),
                                        "requests": len(prepared.requests) + 1,
                                        "pending": [{"request_id": p.request_id,
                                                     "prompt": Path(p.prompt_path).as_posix(),
                                                     "response": Path(p.response_path).as_posix()}]}) from None
                    if sets is None:
                        merge_failed = True
                        failed += 1
                    else:
                        labels = {r["key"]: r["label"] for r in rows}
                        entries = [{"generation": generation, "keep": keep, "keep_label": labels[keep],
                                    "merged": [{"key": k, "label": labels[k]} for k in gone]} for keep, gone in sets]
                        gone_keys = sorted(k for _, gone in sets for k in gone)
                        new_merges = {"merges": merges["merges"] + entries,
                                      "reviewed": sorted(set(keys) - set(gone_keys))}
                        if gone_keys:
                            groups = repoint(groups, new_merges["merges"])
                            with store.transaction():
                                store.run("delete_claims", {"keys": gone_keys})
                            claims, carries = write_claims(store, groups, generation)
                        merged_away = len(gone_keys)
            # Unnamed: every group with no name, including single-document groups, which are never sent to the model.
            unnamed = sum(1 for g in groups if g.label is None)
            props: dict[str, Any] = {"claims_unnamed_groups": unnamed}
            if prepared.requests or merge_asked:
                props |= log.usage()
                props["claims_failed_batches"] = failed
            store.run("upsert_run", {"id": run_id, "props": props})
    except _Pending as waiting:
        return waiting.result, ExitCode.AWAITING_MODEL
    save_groups(run_dir, groups, threshold)
    if new_merges is not None:
        save_merges(run_dir, new_merges)
    result = {
        "sentences": len(prepared.sentences),
        "groups": len(groups),
        "requests": len(prepared.requests) + int(merge_asked),
        "groups_named": len(answers),
        "claims": claims,
        "carries": carries,
        "unnamed_groups": unnamed,
        "failed_batches": failed,
        "claims_merged": merged_away,
        "merge_failed": merge_failed,
    }
    return result, ExitCode.PARTIAL if failed else ExitCode.OK


def plan_claims(config: Any, run_dir: Path) -> dict[str, Any]:
    """The requests ``claims`` would make; writes nothing to the run, calls nothing.

    The run's graph is opened read-only for its counted documents. Grouping
    then runs in an in-memory store that holds those documents' ids and the
    grouped and new subject sentences, so it follows the same indexed path as
    the stage.
    """
    from tracehound.graph.interface import open_memory_store, open_store  # noqa: PLC0415
    from tracehound.model.provider import Plan  # noqa: PLC0415
    from tracehound.runs import graph_path  # noqa: PLC0415

    store = open_store(graph_path(run_dir), read_only=True)
    try:
        run = store.read("run_info")
        generation = int(run[0]["generation"]) if run else 1
        docs = claim_documents(store, run_dir)
    finally:
        store.close()
    work = open_memory_store()
    try:
        work.ensure_schema()
        known = {s.doc_id for g in load_groups(run_dir) for s in g.members}
        work.write("upsert_documents", [{"id": i} for i in sorted(known | {d.id for d in docs})])
        prepared = prepare(config, work, run_dir, generation, docs=docs)
    finally:
        work.close()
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
        hook = getattr(sctx.adapter, "imported_claims", None)
        imported = hook(config.adapter_settings) if callable(hook) else None
        if imported is not None:
            # Claims given with the data are loaded as they are; no model is asked (spec more-adapters, Req 5.4).
            claim_rows, carry_rows = imported
            claim_rows = [r | {"generation": sctx.generation} for r in claim_rows]
            with sctx.store.transaction():
                sctx.store.write("upsert_claims", claim_rows)
                sctx.store.write("upsert_carries", carry_rows)
            sctx.store.run("set_claim_stats")
            return StageOutcome(result={"claims": len(claim_rows), "carries": len(carry_rows), "requests": 0,
                                        "imported": True})
        result, code = find_claims(config, sctx.store, run_dir, sctx.generation, sctx.run_id, chosen,
                                   approved=args.approve_model_calls)
        if code == ExitCode.AWAITING_MODEL:
            warnings = [f"{len(result['pending'])} claims model requests await answers from the agent"]
        elif result.get("merge_failed"):
            warnings = ["the claims merge request failed twice; claims stay unmerged"]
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
    elif outcome.text is None and outcome.result.get("imported"):
        r = outcome.result
        outcome.text = f"claims: {r['claims']} claims carried {r['carries']} times, loaded with the data; no model requests"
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
    "BANNED_WORDS", "GROUPS_FILE", "K_ALL", "MERGES_FILE", "ClaimAnswer", "ClaimDocument", "GroupUpdate",
    "SentenceGroup", "SubjectSentence", "ValidationError", "apply_answers", "build_merge_request",
    "build_requests", "claim_key", "claim_rows",
    "extend_groups", "extend_groups_indexed", "find_claims", "group_sentences", "group_sentences_indexed",
    "load_groups", "normalise_label", "plan_claims", "sample_for_model", "save_groups", "subject_sentences",
    "validate_claims_response", "validate_merge_response", "write_claims",
]
