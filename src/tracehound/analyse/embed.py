"""Local sentence embeddings for grouping claim sentences (Requirements 23.1-23.3).

``HashedEmbedder`` needs no model and no network: each lowercased word
unigram and bigram is hashed with BLAKE2b into one of 256 dimensions with a
sign taken from the same hash, and the vector is scaled to unit length. The
same text always gives the same vector. A text with no words gives the zero
vector, whose cosine similarity with any vector is 0.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

DIMENSIONS = 256
_WORD = re.compile(r"\w+")


@runtime_checkable
class Embedder(Protocol):
    """Turns texts into L2-normalised vectors of ``dimensions`` floats."""

    dimensions: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


def features(text: str) -> list[str]:
    """The lowercased word unigrams and bigrams of ``text``, in order."""
    words = _WORD.findall(text.lower())
    return words + [f"{a} {b}" for a, b in zip(words, words[1:])]


class HashedEmbedder:
    """Signed feature hashing of word unigrams and bigrams into ``dimensions`` dimensions (stdlib only)."""

    def __init__(self, dimensions: int = DIMENSIONS) -> None:
        if dimensions < 1:
            raise ValueError("dimensions must be at least 1")
        self.dimensions = dimensions

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for feature in features(text):
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            vector[(value >> 1) % self.dimensions] += 1.0 if value & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in vector))
        return [x / norm for x in vector] if norm > 0 else vector

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity of two L2-normalised vectors (their dot product); 0 when either is zero."""
    return sum(x * y for x, y in zip(a, b))


__all__ = ["DIMENSIONS", "Embedder", "HashedEmbedder", "cosine", "features"]
