"""Language rules and the ``language`` subcommand (Requirements 25.1-25.10).

The rules use short word lists shipped in ``analyse/lexicons/`` (attribution,
hedges, denial, label patterns, loaded words and unnamed sources). A run adds
loaded words with ``[language] loaded_words`` in ``run.toml``; the run's list
is the union of the shipped list and the additions. Phrases match
case-insensitively, word-bounded, with any run of spaces between their words.

Framing of one carrying sentence (``classify_framing``), first rule that applies:

1. ``denied``: a denial cue is in the sentence and the sentence also names the
   subject (its name or an alias) or holds a word of the claim label.
2. ``hedged``: an attribution cue or a hedge cue is in the sentence, or a quoted
   span of at least ``min_quoted_words`` words (the claim in quotation marks).
3. ``label``: the claim is used as a tag or noun phrase, not linked to the
   subject by a finite verb. Either the sentence starts with a short tag
   followed by a colon or a dash and the tag holds a word of the claim, or the
   sentence holds a word of the claim and has no finite verb (a verbless
   headline, or a possessive or modifier phrase such as "the resignation row").
   Finite verbs are found with a word list and simple suffixes from
   ``label_patterns.toml``; this is a heuristic and its precision is measured
   with ``language --sample`` and ``language --review``.
4. ``asserted``: otherwise.

The ``language`` stage (news and posts, after ``claims``) classifies every
carrying sentence of each CARRIES relationship, read from
``collect/extracted.jsonl``, and sets on the relationship ``how`` (the framing
of its earliest carrying sentence) and the count of carrying sentences per
framing. For every counted document it sets the loaded-word counts over the
headline and the subject sentences (each sentence once, also when the headline
is a subject sentence; every word-bounded, case-insensitive match counted) and
the count of unnamed-source phrases over the whole text
(non-overlapping matches). A rerun on the same graph writes the same values.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import re
import tomllib
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tracehound.cli import Command, CommandResult, Context, register

if TYPE_CHECKING:
    from tracehound.collect.records import ExtractedDocument
    from tracehound.graph.interface import GraphStore
    from tracehound.runs import StageContext, StageOutcome

STAGE = "language"
FRAMINGS = ("asserted", "hedged", "denied", "label")
LEXICON_FILES = ("attribution.toml", "hedges.toml", "denial.toml", "label_patterns.toml", "loaded_words.toml",
                 "unnamed_sources.toml")


# ---------------------------------------------------------------------------
# Lexicons
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LabelPatterns:
    """The label heuristic's settings from ``label_patterns.toml``."""

    tag_separators: tuple[str, ...]
    max_tag_words: int
    min_claim_word: int
    claim_prefix: int
    min_suffix_word: int
    finite_suffixes: tuple[str, ...]
    contraction_suffixes: tuple[str, ...]
    stopwords: frozenset[str]
    finite_verbs: frozenset[str]


@dataclass(frozen=True)
class Lexicons:
    """Every word list the language rules use; ``loaded_words`` already holds the run's additions."""

    attribution: tuple[str, ...]
    quote_pairs: tuple[tuple[str, str], ...]
    min_quoted_words: int
    hedges: tuple[str, ...]
    denial: tuple[str, ...]
    loaded_words: tuple[str, ...]
    unnamed_sources: tuple[str, ...]
    label: LabelPatterns
    sha256: str


def _strings(data: Mapping[str, Any], key: str) -> tuple[str, ...]:
    return tuple(str(v) for v in data.get(key, ()))


def _union(*lists: Iterable[str]) -> tuple[str, ...]:
    """The words of every list, lowercased, first occurrence kept, blanks dropped."""
    seen: dict[str, None] = {}
    for words in lists:
        for word in words:
            w = " ".join(str(word).split()).lower()
            if w:
                seen.setdefault(w, None)
    return tuple(seen)


def load_lexicons(extra_loaded_words: Iterable[str] = ()) -> Lexicons:
    """The shipped lexicons with ``extra_loaded_words`` (from ``run.toml``) added to the loaded words."""
    folder = resources.files("tracehound.analyse") / "lexicons"
    raw = {name: (folder / name).read_bytes() for name in LEXICON_FILES}
    data = {name: tomllib.loads(text.decode("utf-8")) for name, text in raw.items()}
    extra = tuple(extra_loaded_words)
    digest = hashlib.sha256()
    for name in LEXICON_FILES:
        digest.update(name.encode() + b"\n" + raw[name] + b"\n")
    digest.update("\n".join(_union(extra)).encode())
    att, lab = data["attribution.toml"], data["label_patterns.toml"]
    label = LabelPatterns(
        tag_separators=_strings(lab, "tag_separators"), max_tag_words=int(lab["max_tag_words"]),
        min_claim_word=int(lab["min_claim_word"]), claim_prefix=int(lab["claim_prefix"]),
        min_suffix_word=int(lab["min_suffix_word"]), finite_suffixes=_strings(lab, "finite_suffixes"),
        contraction_suffixes=_strings(lab, "contraction_suffixes"),
        stopwords=frozenset(w.lower() for w in _strings(lab, "stopwords")),
        finite_verbs=frozenset(w.lower() for w in _strings(lab, "finite_verbs")))
    return Lexicons(
        attribution=_union(_strings(att, "phrases")),
        quote_pairs=tuple((str(a), str(b)) for a, b in att.get("quote_pairs", ())),
        min_quoted_words=int(att.get("min_quoted_words", 2)),
        hedges=_union(_strings(data["hedges.toml"], "words")),
        denial=_union(_strings(data["denial.toml"], "phrases")),
        loaded_words=_union(_strings(data["loaded_words.toml"], "words"), extra),
        unnamed_sources=_union(_strings(data["unnamed_sources.toml"], "phrases")),
        label=label, sha256=digest.hexdigest())


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def _phrase_source(phrase: str) -> str:
    return r"(?<!\w)" + r"\s+".join(re.escape(w) for w in phrase.split()) + r"(?!\w)"


@functools.lru_cache(maxsize=256)
def _alternation(phrases: tuple[str, ...]) -> re.Pattern[str] | None:
    """One pattern matching any phrase, longest first, so matches do not overlap and the longest wins."""
    if not phrases:
        return None
    ordered = sorted(phrases, key=lambda p: (-len(p), p))
    return re.compile("|".join(_phrase_source(p) for p in ordered), re.IGNORECASE)


@functools.lru_cache(maxsize=1024)
def _phrase(phrase: str) -> re.Pattern[str]:
    return re.compile(_phrase_source(phrase), re.IGNORECASE)


def has_any(text: str, phrases: tuple[str, ...]) -> bool:
    pattern = _alternation(phrases)
    return bool(pattern and pattern.search(text))


def _has_quoted_span(text: str, lex: Lexicons) -> bool:
    for open_, close in lex.quote_pairs:
        for m in re.finditer(re.escape(open_) + r"([^" + re.escape(open_ + close) + r"]+)" + re.escape(close), text):
            if len(m.group(1).split()) >= lex.min_quoted_words:
                return True
    return False


_WORD = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")


def _words(text: str) -> list[str]:
    return [w.replace("\u2019", "'").lower() for w in _WORD.findall(text)]


def claim_words(claim_label: str, lex: Lexicons) -> tuple[str, ...]:
    """The words of the claim label of at least ``min_claim_word`` letters that are not stopwords."""
    return tuple(w for w in _words(claim_label)
                 if len(w) >= lex.label.min_claim_word and w not in lex.label.stopwords and not w.isdigit())


def _same_word(a: str, b: str, prefix: int) -> bool:
    a, b = a.removesuffix("'s"), b.removesuffix("'s")
    n = min(prefix, len(a), len(b))
    return a[:n] == b[:n] and (n == prefix or a == b or a.startswith(b) or b.startswith(a))


def _holds_claim(text: str, words: Sequence[str], lex: Lexicons) -> bool:
    return any(_same_word(w, c, lex.label.claim_prefix) for w in _words(text) for c in words)


def has_finite_verb(text: str, lex: Lexicons) -> bool:
    """True when a word is in ``finite_verbs``, ends in a finite suffix (long words) or a contraction."""
    lp = lex.label
    for w in _words(text):
        if w in lp.finite_verbs or any(w.endswith(s) for s in lp.contraction_suffixes):
            return True
        if len(w) >= lp.min_suffix_word and any(w.endswith(s) for s in lp.finite_suffixes):
            return True
    return False


def _tag(text: str, lex: Lexicons) -> str | None:
    """The leading tag when the sentence starts with at most ``max_tag_words`` words and a separator."""
    found = [(i, s) for s in lex.label.tag_separators if (i := text.find(s)) > 0]
    if not found:
        return None
    index, _ = min(found)
    tag = text[:index].strip()
    return tag if 1 <= len(tag.split()) <= lex.label.max_tag_words else None


def is_label(sentence_text: str, claim_label: str, lex: Lexicons) -> bool:
    words = claim_words(claim_label, lex)
    if not words:
        return False
    tag = _tag(sentence_text, lex)
    if tag is not None and _holds_claim(tag, words, lex):
        return True
    return _holds_claim(sentence_text, words, lex) and not has_finite_verb(sentence_text, lex)


def denies_subject(sentence_text: str, claim_label: str, lex: Lexicons,
                   subject_patterns: Sequence[re.Pattern[str]] = ()) -> bool:
    """True when a denial cue is in the sentence and the sentence names the subject or holds a claim word."""
    if not has_any(sentence_text, lex.denial):
        return False
    if any(p.search(sentence_text) for p in subject_patterns):
        return True
    words = claim_words(claim_label, lex)
    return bool(words) and _holds_claim(sentence_text, words, lex)


def classify_framing(sentence_text: str, claim_label: str, lex: Lexicons,
                     subject_patterns: Sequence[re.Pattern[str]] = ()) -> str:
    """``"denied"``, ``"hedged"``, ``"label"`` or ``"asserted"`` for one carrying sentence (Requirements
    25.1-25.4); the rules are applied in that order. A denial cue counts only when the sentence also names the
    subject (``subject_patterns``) or holds a word of the claim label."""
    if denies_subject(sentence_text, claim_label, lex, subject_patterns):
        return "denied"
    if has_any(sentence_text, lex.attribution) or has_any(sentence_text, lex.hedges) \
            or _has_quoted_span(sentence_text, lex):
        return "hedged"
    if is_label(sentence_text, claim_label, lex):
        return "label"
    return "asserted"


def loaded_in_sentence(sentence: str, lex: Lexicons) -> list[str]:
    """The loaded words found in one sentence, each once, in lexicon order."""
    return [w for w in lex.loaded_words if _phrase(w).search(sentence)]


def count_loaded(sentences: Iterable[str], lex: Lexicons) -> dict[str, int]:
    """Loaded word -> number of word-bounded, case-insensitive matches over the given sentences, every match
    counted (Requirement 25.3)."""
    counts: Counter[str] = Counter()
    for sentence in sentences:
        for word in lex.loaded_words:
            n = len(_phrase(word).findall(sentence))
            if n:
                counts[word] += n
    return dict(sorted(counts.items()))


def unnamed_matches(text: str, lex: Lexicons) -> list[re.Match[str]]:
    """Non-overlapping unnamed-source phrase matches over ``text``, longest phrase first (Requirement 25.4)."""
    pattern = _alternation(lex.unnamed_sources)
    return list(pattern.finditer(text)) if pattern else []


# ---------------------------------------------------------------------------
# Documents read from the run folder
# ---------------------------------------------------------------------------


def counted_documents(store: GraphStore, run_dir: Path) -> list[ExtractedDocument]:
    """The counted documents of the graph with their extracted text and sentences (sentence 0 is the headline)."""
    from tracehound.analyse.cite_stage import kept_documents  # noqa: PLC0415

    return kept_documents(run_dir, {str(r["id"]) for r in store.read("counted_documents")})


def subject_indexes(doc: ExtractedDocument, patterns: Sequence[re.Pattern[str]]) -> list[int]:
    """Index 0 (the headline) and the indexes of the sentences that mention the subject, each once, in order."""
    found = {i for i, s in enumerate(doc.sentences) if s and any(p.search(s) for p in patterns)}
    if doc.sentences:
        found.add(0)
    return sorted(found)


def carrying_framings(carrier: Mapping[str, Any], doc: ExtractedDocument, lex: Lexicons,
                      subject_patterns: Sequence[re.Pattern[str]] = ()) -> list[tuple[int, str]]:
    """``(sentence index, framing)`` of every carrying sentence of one CARRIES row that the document holds."""
    label = str(carrier.get("label") or "")
    out = []
    for index in sorted({int(i) for i in carrier.get("sentence_indexes") or ()}):
        if 0 <= index < len(doc.sentences):
            out.append((index, classify_framing(doc.sentences[index], label, lex, subject_patterns)))
    return out


# ---------------------------------------------------------------------------
# The stage
# ---------------------------------------------------------------------------


def framing_rows(store: GraphStore, docs: Mapping[str, ExtractedDocument], lex: Lexicons,
                 subject_patterns: Sequence[re.Pattern[str]] = ()) -> list[dict[str, Any]]:
    """One ``set_framing`` row per CARRIES relationship of a counted document with a readable carrying sentence."""
    rows = []
    for carrier in store.read("claim_carriers"):
        doc = docs.get(str(carrier["doc_id"]))
        if doc is None:
            continue
        framings = carrying_framings(carrier, doc, lex, subject_patterns)
        if not framings:
            continue
        counts = Counter(f for _, f in framings)
        rows.append({"doc_id": doc.id, "claim_key": carrier["claim"], "how": framings[0][1],
                     **{f: counts.get(f, 0) for f in FRAMINGS}})
    return rows


def language_count_rows(docs: Iterable[ExtractedDocument], patterns: Sequence[re.Pattern[str]],
                        lex: Lexicons) -> list[dict[str, Any]]:
    """One ``set_language_counts`` row per counted document (Requirements 25.3, 25.4)."""
    rows = []
    for doc in docs:
        loaded = count_loaded((doc.sentences[i] for i in subject_indexes(doc, patterns)), lex)
        rows.append({"id": doc.id, "loaded_words": json.dumps(loaded, sort_keys=True, separators=(",", ":")),
                     "loaded_words_total": sum(loaded.values()),
                     "unnamed_sources": len(unnamed_matches(doc.text or "", lex))})
    return rows


def language_stage(ctx: StageContext, config: Any) -> StageOutcome:
    """The body of the ``language`` stage (Requirements 25.1-25.10)."""
    from tracehound.runs import StageOutcome  # noqa: PLC0415

    lex = load_lexicons(config.language.loaded_words)
    store = ctx.store
    docs = {d.id: d for d in counted_documents(store, ctx.run_dir)}
    patterns = config.subject.patterns()
    framing = framing_rows(store, docs, lex, patterns)
    counts = language_count_rows(docs.values(), patterns, lex)
    with store.transaction():
        if framing:
            store.write("set_framing", framing)
        if counts:
            store.write("set_language_counts", counts)
        store.run("upsert_run", {"id": ctx.run_id, "props": {"lexicon_sha256": lex.sha256}})
    by_how = Counter(r["how"] for r in framing)
    result = {
        "carries": len(framing),
        "framing": {f: by_how.get(f, 0) for f in FRAMINGS},
        "documents": len(counts),
        "documents_with_loaded_words": sum(1 for r in counts if r["loaded_words_total"] > 0),
        "documents_with_unnamed_sources": sum(1 for r in counts if r["unnamed_sources"] > 0),
    }
    return StageOutcome(result=result)


def _language_handler(args: argparse.Namespace, ctx: Context) -> CommandResult:
    """``tracehound language <run> [--sample N [--holdout] | --review CSV]`` (Requirements 25.1-25.10,
    44.1-44.7)."""
    from tracehound.adapters.base import get_adapter  # noqa: PLC0415
    from tracehound.analyse import review  # noqa: PLC0415
    from tracehound.config import load_run_config  # noqa: PLC0415
    from tracehound.errors import UsageError  # noqa: PLC0415
    from tracehound.runs import CONFIG_NAME, check_run_name, read_manifest, run_stage  # noqa: PLC0415

    run_dir = Path(ctx.runs_dir) / check_run_name(args.run)
    read_manifest(run_dir)
    config = load_run_config(run_dir / CONFIG_NAME)
    if args.holdout and args.sample is None:
        raise UsageError("--holdout needs --sample N", code="usage.args", field="holdout")
    if args.sample is not None and args.review is not None:
        raise UsageError("--sample and --review cannot be used together", code="usage.args", field="review")
    if args.sample is not None:
        return review.sample_command(run_dir, config, args.sample, holdout=args.holdout)
    if args.review is not None:
        return review.review_command(run_dir, config, Path(args.review))

    adapter = get_adapter(config.adapter)
    outcome = run_stage(STAGE, run_dir, adapter, lambda sctx: language_stage(sctx, config))
    r = outcome.result
    if outcome.text is None and "framing" in r:
        f = r["framing"]
        outcome.text = (f"language: {r['carries']} carrying edges: {f['asserted']} asserted, {f['hedged']} hedged, "
                        f"{f['denied']} denied, {f['label']} label; {r['documents_with_loaded_words']} of "
                        f"{r['documents']} documents with loaded words, {r['documents_with_unnamed_sources']} with "
                        "unnamed sources")
    return outcome


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _configure_language(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run", help="run name")
    parser.add_argument("--sample", type=_positive, default=None, metavar="N",
                        help="write a review sample of N items per rule family to review/")
    parser.add_argument("--holdout", action="store_true", default=False,
                        help="with --sample: write the holdout sample, disjoint from the main sample")
    parser.add_argument("--review", default=None, metavar="CSV",
                        help="score a marked review sample and store precision and recall on the run")


register(Command(name="language", help="classify claim framing and count loaded words and unnamed sources",
                 configure=_configure_language, handler=_language_handler))


__all__ = ["FRAMINGS", "LabelPatterns", "Lexicons", "carrying_framings", "classify_framing", "claim_words",
           "count_loaded", "counted_documents", "denies_subject", "framing_rows", "has_finite_verb", "is_label",
           "language_count_rows", "language_stage", "load_lexicons", "loaded_in_sentence", "subject_indexes",
           "unnamed_matches"]
