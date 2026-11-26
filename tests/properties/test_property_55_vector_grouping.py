"""Property 55: grouping through Relate's vector index equals the reference grouping.

Sentence sets are drawn from a palette of vectors (basis vectors, sums of two
and of three basis vectors, and the zero vector), so that a sentence is often
equally similar to two leaders, some leaders fall just below the threshold but
inside the candidate margin, and there are more leaders than the search window
``k``. The indexed path groups them in a store, from scratch and then as an
extension with the rest of the sentences. The reference ``extend_groups`` runs
on the FLOAT32 embeddings read back from the graph. Groups, leaders, members,
group ids and the groups to name are equal.

Validates: Requirements 49.3, 49.4, 49.5, 49.6.
"""

# tracehound-v1 Property 55: Vector-index grouping equals reference grouping

from __future__ import annotations

import math
import tempfile
from collections.abc import Sequence
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.analyse.claims import (
    SubjectSentence,
    extend_groups,
    extend_groups_indexed,
    sentence_key,
)
from tracehound.analyse.embed import DIMENSIONS
from tracehound.graph.interface import open_store

AXES = 6
DOCS = ("d-0", "d-1", "d-2", "d-3")
TIMES = (None, "2025-03-01T08:00:00Z", "2025-03-02T08:00:00Z")


def _vector(spec: str) -> list[float]:
    """The unit vector for ``spec``: ``"z"`` is zero, otherwise digits naming the basis axes summed."""
    out = [0.0] * DIMENSIONS
    if spec == "z":
        return out
    for axis in spec:
        out[int(axis)] += 1.0
    norm = math.sqrt(sum(x * x for x in out))
    return [x / norm for x in out]


class PaletteEmbedder:
    """Embeds a text ``"v<spec> ..."`` as the palette vector of ``spec``."""

    dimensions = DIMENSIONS

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [_vector(t.split()[0][1:]) for t in texts]


class StoredEmbedder:
    """Embeds each text as the FLOAT32 vector stored in the graph for a sentence with that text."""

    dimensions = DIMENSIONS

    def __init__(self, by_text: dict[str, list[float]]) -> None:
        self.by_text = by_text

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.by_text[t] for t in texts]


_spec = st.one_of(
    st.just("z"),
    st.integers(0, AXES - 1).map(str),
    st.lists(st.integers(0, AXES - 1), min_size=2, max_size=2, unique=True).map(lambda a: "".join(map(str, a))),
    st.lists(st.integers(0, AXES - 1), min_size=3, max_size=3, unique=True).map(lambda a: "".join(map(str, a))),
)


@st.composite
def _sentences(draw) -> list[SubjectSentence]:
    count = draw(st.integers(1, 14))
    out = []
    for n in range(count):
        doc = draw(st.sampled_from(DOCS))
        spec = draw(_spec)
        # Some texts repeat exactly, so group ids collide and take the position-seeded form.
        tail = draw(st.sampled_from(["", f" s{n}"]))
        out.append(SubjectSentence(doc, n, f"v{spec}{tail}", draw(st.sampled_from(TIMES))))
    return out


@settings(deadline=None)
@given(sentences=_sentences(), split=st.integers(0, 14), k_max=st.integers(1, 3))
def test_vector_index_grouping_equals_reference(sentences, split, k_max):
    """Indexed grouping, from scratch and as an extension, equals the reference on the stored embeddings
    (Requirements 49.3, 49.4, 49.5, 49.6)."""
    first, rest = sentences[:split], sentences[split:]
    embedder = PaletteEmbedder()
    with tempfile.TemporaryDirectory() as tmp:
        store = open_store(Path(tmp) / "graph.rl")
        try:
            store.ensure_schema()
            store.write("upsert_documents", [{"id": d} for d in DOCS])
            with store.transaction():
                one = extend_groups_indexed(store, [], first, embedder, k_max=k_max)
            with store.transaction():
                two = extend_groups_indexed(store, one.groups, rest, embedder, k_max=k_max)
            stored = store.read("sentence_embeddings", {"limit": 1000})
        finally:
            store.close()

    vectors = {row["key"]: row["embedding"] for row in stored}
    assert sorted(vectors) == sorted(sentence_key(*s.key) for s in sentences)
    by_text = {s.clipped: vectors[sentence_key(*s.key)] for s in sentences}
    reference = StoredEmbedder(by_text)
    ref_one = extend_groups([], first, reference)
    ref_two = extend_groups(ref_one.groups, rest, reference)
    assert one == ref_one
    assert two == ref_two

    # The graph holds each sentence's group and leader flag as the groups say.
    flags = {row["key"]: (row["group_id"], row["leader"]) for row in stored}
    expected = {sentence_key(*m.key): (g.group_id, m.key == g.leader.key) for g in two.groups for m in g.members}
    assert flags == expected
