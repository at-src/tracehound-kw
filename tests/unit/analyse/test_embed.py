"""The local hashed embedder used to group claim sentences (Requirements 23.2, 23.3)."""

from __future__ import annotations

import math

from tracehound.analyse.embed import HashedEmbedder, cosine


def test_hashed_embedder_is_deterministic_normalised_and_zero_safe():
    """Same text, same unit vector; similar texts score higher than unrelated ones; no words gives zero
    (Requirements 23.2, 23.3)."""
    e = HashedEmbedder()
    a, b, c, z = e.embed(["The Harbour Board approved the pier", "the harbour board approved the pier!",
                          "Rain is expected over the weekend", "... --"])
    assert e.dimensions == 256 and len(a) == 256
    assert a == HashedEmbedder().embed(["The Harbour Board approved the pier"])[0]
    assert math.isclose(sum(x * x for x in a), 1.0)
    assert math.isclose(cosine(a, b), 1.0)
    assert cosine(a, c) < 0.6
    assert all(x == 0.0 for x in z) and cosine(a, z) == 0.0
