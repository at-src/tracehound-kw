"""URL canonicalisation and copy collapse (Requirements 9.1-9.10).

``canonicalise_url`` maps the variants of one address (tracking parameters,
fragments, ``www.``/``m.``/``amp.`` hosts, AMP paths, trailing slashes, mirror
domains of a source) to one canonical URL.

``collapse`` keeps one document per group of copies: the same canonical URL or
external id, an adapter rule, or near-duplicate text by MinHash estimate of
word 5-gram Jaccard similarity. Documents already stored are kept first and
never replaced. A copy always points at a kept document, never at another copy.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from tracehound.collect.records import ExtractedDocument

if TYPE_CHECKING:
    from tracehound.profiles import SourceProfile

# ---------------------------------------------------------------------------
# URL canonicalisation
# ---------------------------------------------------------------------------

_DEFAULT_PORTS = {"http": 80, "https": 443}
_TRACKING_NAMES = frozenset({"fbclid", "gclid", "ocid"})
_HOST_PREFIXES = ("www.", "m.", "amp.")


def _strip_host(host: str) -> str:
    """``host`` without leading ``www.``, ``m.`` and ``amp.`` labels, keeping at least two labels."""
    changed = True
    while changed:
        changed = False
        for prefix in _HOST_PREFIXES:
            rest = host[len(prefix):]
            if host.startswith(prefix) and "." in rest:
                host, changed = rest, True
    return host


def _drop_param(name: str, value: str) -> bool:
    folded = name.casefold()
    return (folded.startswith("utm_") or folded in _TRACKING_NAMES
            or (folded == "amp" and value == "1"))


def _clean_path(path: str) -> str:
    while True:
        stripped = path.rstrip("/")
        if stripped.casefold().endswith("/amp"):
            path = stripped[:-4]
            continue
        return stripped or "/"


def canonicalise_url(url: str, profile: SourceProfile | None = None) -> str:
    """The canonical form of ``url``; idempotent. A URL without a host is returned trimmed and unchanged."""
    url = url.strip()
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return url
    if not host:
        return url
    scheme = parts.scheme.lower()
    host = _strip_host(host.lower().rstrip("."))
    if profile is not None:
        for domain in profile.domains:
            if _strip_host(domain.strip().lower().rstrip(".")) == host:
                host = profile.domains[0].strip().lower().rstrip(".")
                break
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != _DEFAULT_PORTS.get(scheme):
        netloc = f"{netloc}:{port}"
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _drop_param(k, v)]
    query = urlencode(sorted(params))
    return urlunsplit((scheme, netloc, _clean_path(parts.path), query, ""))


def owner_profile(url: str, profiles: Mapping[str, SourceProfile]) -> str | None:
    """The key of the first profile (by key order) whose domains hold ``url``'s host, or ``None``.

    Hosts and domains are compared without leading ``www.``, ``m.`` and ``amp.``
    labels and without a port, the rule ``canonicalise_url`` uses to map a
    profile's domains to its first domain.
    """
    try:
        host = urlsplit(url.strip()).hostname
    except ValueError:
        return None
    if not host:
        return None
    host = _strip_host(host.lower().rstrip("."))
    for key in sorted(profiles):
        for domain in profiles[key].domains:
            if _strip_host(domain.strip().lower().rstrip(".")) == host:
                return key
    return None


def canonicalise_owned(url: str, profiles: Mapping[str, SourceProfile]) -> str:
    """``url`` canonicalised with its owning profile (``owner_profile``), or with none when no profile owns it."""
    key = owner_profile(url, profiles)
    return canonicalise_url(url, profiles[key] if key is not None else None)


# ---------------------------------------------------------------------------
# Text signatures
# ---------------------------------------------------------------------------

_WORD = re.compile(r"\w+")
NUM_PERM = 128


def shingles(text: str, n: int = 5) -> set[str]:
    """Word ``n``-grams of the lowercased text; a text shorter than ``n`` words is one shingle."""
    words = _WORD.findall(text.lower())
    if not words:
        return set()
    if len(words) < n:
        return {" ".join(words)}
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def minhash(items: Iterable[str], num_perm: int = NUM_PERM) -> tuple[int, ...]:
    """MinHash signature: per permutation, the least 64-bit BLAKE2b hash salted with the permutation index."""
    encoded = [s.encode("utf-8") for s in items]
    if not encoded:
        return ()
    out: list[int] = []
    for i in range(num_perm):
        salt = i.to_bytes(16, "little")
        out.append(min(int.from_bytes(hashlib.blake2b(e, digest_size=8, salt=salt).digest(), "little")
                       for e in encoded))
    return tuple(out)


def jaccard_estimate(a: Sequence[int], b: Sequence[int]) -> float:
    """Share of positions where two signatures agree; 0.0 when either is empty or they differ in length."""
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(1 for x, y in zip(a, b) if x == y) / len(a)


# ---------------------------------------------------------------------------
# Collapse
# ---------------------------------------------------------------------------

CopyRule = Literal["canonical_url", "external_id", "adapter", "near_duplicate_text"]
DedupRule = Callable[[ExtractedDocument, Mapping[str, ExtractedDocument]], "str | None"]
MEDIA_TYPES = frozenset({"video", "podcast", "liveblog"})
MAX_COPY_URLS = 50


@dataclass(frozen=True)
class StoredSignature:
    """A kept document already in the graph."""

    id: str
    keys: tuple[str, ...]          # canonical URL, copy URLs, external ids
    minhash: tuple[int, ...]
    published_at: str | None


@dataclass(frozen=True)
class CopyDecision:
    id: str
    kept: str                      # the kept document's id; the document's own id when it is kept
    rule: CopyRule | None          # None when the document is kept


@dataclass(frozen=True)
class CollapsedDocument:
    doc: ExtractedDocument
    copies: int
    copy_sources: tuple[str, ...]
    copy_urls: tuple[str, ...]
    earliest_copy_at: str | None


def _keys(doc: ExtractedDocument) -> tuple[str, ...]:
    return (doc.canonical_url, *doc.external_ids)


def signature_of(doc: ExtractedDocument, copy_urls: Iterable[str] = ()) -> StoredSignature:
    """The stored signature of a kept document, with the canonical URLs of its copies when known."""
    keys = tuple(dict.fromkeys((doc.canonical_url, *copy_urls, *doc.external_ids)))
    sig = minhash(shingles(doc.text)) if doc.text.strip() else ()
    return StoredSignature(doc.id, keys, sig, doc.published_at)


def collapse(docs: Iterable[ExtractedDocument], rules: Sequence[DedupRule] = (), *,
             existing: Iterable[StoredSignature] = (), threshold: float = 0.9,
             kind_of: Callable[[str], int] | None = None,
             ) -> tuple[list[CopyDecision], list[CollapsedDocument]]:
    """Decide which documents are copies; returns decisions and the new kept documents, both by id.

    Documents are taken stories before media, earliest first, news services
    first (``kind_of(source)``, lower first), then by id. Each is a copy by,
    in order: (1) a canonical URL or external id already kept, (2) the first
    adapter rule returning a kept id, (3) estimated Jaccard similarity of at
    least ``threshold`` with a kept text (best match, ties by smallest id).
    """
    rank = kind_of or (lambda _source: 0)
    by_key: dict[str, str] = {}
    signatures: dict[str, tuple[int, ...]] = {}
    known_ids: set[str] = set()
    for sig in sorted(existing, key=lambda s: s.id):
        if sig.id in known_ids:
            continue
        known_ids.add(sig.id)
        for key in sig.keys:
            by_key.setdefault(key, sig.id)
        if sig.minhash:
            signatures[sig.id] = sig.minhash

    ordered = sorted(docs, key=lambda d: (d.type in MEDIA_TYPES, d.published_at or "9999",
                                          rank(d.source), d.id))
    kept_docs: dict[str, ExtractedDocument] = {}
    decisions: list[CopyDecision] = []
    copies_of: dict[str, list[ExtractedDocument]] = {}
    existing_ids = frozenset(known_ids)
    decided: set[str] = set()

    for doc in ordered:
        if doc.id in decided:
            continue  # a repeat of a document already decided in this call
        decided.add(doc.id)
        if doc.id in existing_ids:
            decisions.append(CopyDecision(doc.id, doc.id, None))  # already stored and kept
            continue
        target: str | None = None
        rule: CopyRule | None = None

        if doc.canonical_url in by_key:
            target, rule = by_key[doc.canonical_url], "canonical_url"
        else:
            hits = sorted(by_key[e] for e in doc.external_ids if e in by_key)
            if hits:
                target, rule = hits[0], "external_id"

        if target is None:
            for adapter_rule in rules:
                found = adapter_rule(doc, kept_docs)
                if found is not None and found != doc.id and (found in kept_docs or found in known_ids):
                    target, rule = found, "adapter"
                    break

        sig = minhash(shingles(doc.text)) if doc.text.strip() else ()
        if target is None and sig:
            best: tuple[float, str] | None = None
            for kept_id, kept_sig in signatures.items():
                score = jaccard_estimate(sig, kept_sig)
                if score >= threshold and (best is None or (-score, kept_id) < (-best[0], best[1])):
                    best = (score, kept_id)
            if best is not None:
                target, rule = best[1], "near_duplicate_text"

        if target is None:
            kept_docs[doc.id] = doc
            known_ids.add(doc.id)
            for key in _keys(doc):
                by_key.setdefault(key, doc.id)
            if sig:
                signatures[doc.id] = sig
            decisions.append(CopyDecision(doc.id, doc.id, None))
        else:
            for key in _keys(doc):
                by_key.setdefault(key, target)
            copies_of.setdefault(target, []).append(doc)
            decisions.append(CopyDecision(doc.id, target, rule))

    collapsed: list[CollapsedDocument] = []
    for kept_id in sorted(kept_docs):
        doc = kept_docs[kept_id]
        copies = copies_of.get(kept_id, [])
        dates = [c.published_at for c in copies if c.published_at]
        earliest = min(dates) if dates else None
        if earliest is not None and doc.published_at is not None and earliest >= doc.published_at:
            earliest = None
        collapsed.append(CollapsedDocument(
            doc=doc,
            copies=len(copies),
            copy_sources=tuple(sorted({c.source for c in copies})),
            copy_urls=tuple(sorted({c.canonical_url for c in copies}))[:MAX_COPY_URLS],
            earliest_copy_at=earliest,
        ))
    return sorted(decisions, key=lambda d: d.id), collapsed
