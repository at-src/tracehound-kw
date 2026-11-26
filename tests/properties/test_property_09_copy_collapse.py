"""Property 9: copy collapse gives the same decisions in any input order, and kept documents collapse to themselves.

Validates: Requirements 9.5, 9.7
"""

# tracehound-v1 Property 9: Copy collapse is idempotent and order-independent

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from tracehound.collect.dedup import collapse
from tracehound.collect.records import ExtractedDocument, doc_id

_TEXTS = ["", " ".join(f"a{i} b{i}" for i in range(40)), " ".join(f"a{i} b{i}" for i in range(39)) + " z",
          " ".join(f"c{i} d{i}" for i in range(40)), "short text only"]
_URLS = [f"https://site{i % 3}.test/story/{i}" for i in range(6)]


@st.composite
def _docs(draw) -> list[ExtractedDocument]:
    n = draw(st.integers(1, 8))
    docs = []
    for i in range(n):
        url = f"https://doc.test/{i}"
        published = draw(st.none() | st.sampled_from(["2025-03-01T08:00:00Z", "2025-03-01T09:00:00Z",
                                                      "2025-03-02T00:00:00Z"]))
        docs.append(ExtractedDocument(
            id=doc_id(url), source=draw(st.sampled_from(["s1", "s2", "s3"])), profile="p", url=url,
            canonical_url=draw(st.sampled_from(_URLS)),
            external_ids=tuple(draw(st.lists(st.sampled_from(["doi:1", "doi:2", "doi:3"]), max_size=2, unique=True))),
            headline=draw(st.sampled_from(["H1", "H2"])), headline_rebuilt=False, summary="", authors=(),
            venue=None, published_at=published, date=published[:10] if published else None, date_estimated=False,
            type=draw(st.sampled_from(["story", "story", "video"])), found_by="listing", access="direct",
            text=draw(st.sampled_from(_TEXTS)), sentences=(), links=(), references=(), text_status="full"))
    return docs


def _same_headline(doc, kept):
    return next((k for k, d in sorted(kept.items()) if d.headline == doc.headline and d.type != doc.type), None)


@settings(max_examples=100, deadline=None)
@given(docs=_docs(), data=st.data())
def test_copy_collapse_idempotent_and_order_independent(docs, data):
    rules = [_same_headline]
    decisions, kept = collapse(docs, rules)
    shuffled = data.draw(st.permutations(docs))
    assert collapse(shuffled, rules) == (decisions, kept)

    kept_ids = {c.doc.id for c in kept}
    assert all(d.kept in kept_ids for d in decisions)  # no chains
    again, kept_again = collapse([c.doc for c in kept], rules)
    assert all(d.rule is None for d in again)
    assert [c.doc.id for c in kept_again] == sorted(kept_ids)
