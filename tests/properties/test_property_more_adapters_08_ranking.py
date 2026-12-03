"""Property 8: ranking is deterministic and complete.

Small candidate sets with tied citation counts, overlapping reference lists,
roots and co-citation counts are ranked by both methods and both kinds. The
order is the same on a repeat and on shuffled input, every candidate appears
exactly once, and ``rank = "cited_by"`` is the sort by
``(-cited_by_count, work id)``.

Validates: Requirements 9.1, 9.2, 9.3.
"""

# more-adapters Property 8: Ranking is deterministic and complete

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from tracehound.adapters.papers import rank_candidates, short_id

IDS = range(1, 25)


def _record(n: int, cited: int, refs: list[int], year: int | None) -> dict:
    return {"id": f"https://openalex.org/W{n}", "cited_by_count": cited, "publication_year": year,
            "referenced_works": [f"https://openalex.org/W{r}" for r in refs]}


_refs = st.lists(st.sampled_from(IDS), max_size=5)


@st.composite
def _records(draw, min_size: int, max_size: int) -> list[dict]:
    ids = draw(st.lists(st.sampled_from(IDS), min_size=min_size, max_size=max_size, unique=True))
    return [_record(n, draw(st.integers(0, 3)), draw(_refs), draw(st.one_of(st.none(), st.integers(2000, 2026))))
            for n in ids]


@given(data=st.data(), candidates=_records(0, 10), roots=_records(0, 3), kind=st.sampled_from(["references", "citing"]),
       rank=st.sampled_from(["cocitation", "cited_by"]), end_year=st.integers(2015, 2030))
def test_ranking_is_deterministic_and_complete(data, candidates, roots, kind, rank, end_year):
    """Same order on repeat and on shuffled input; each candidate once; cited_by is the citation-count sort
    (Requirements 9.1, 9.2, 9.3)."""
    cocited = data.draw(st.dictionaries(st.sampled_from([f"W{n}" for n in IDS]), st.integers(0, 4), max_size=8))

    def order(cands: list[dict]) -> list[str]:
        out = rank_candidates(cands, roots, kind=kind, rank=rank, cocited=cocited, window_end_year=end_year)
        return [short_id(r["id"]) for r in out]

    first = order(candidates)
    assert order(candidates) == first
    assert order(data.draw(st.permutations(candidates))) == first
    assert sorted(first) == sorted(short_id(r["id"]) for r in candidates)
    assert len(set(first)) == len(first)
    if rank == "cited_by":
        expected = sorted(candidates, key=lambda r: (-r["cited_by_count"], short_id(r["id"])))
        assert first == [short_id(r["id"]) for r in expected]
