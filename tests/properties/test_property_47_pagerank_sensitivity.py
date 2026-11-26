"""Property 47: every PageRank sensitivity variant matches networkx with its damping and weighting, the main
scores do not depend on whether the variants ran, and the Spearman agreement is well formed.

Validates: Requirements 45.1, 45.2, 45.3.
"""

# tracehound-v1 Property 47: PageRank sensitivity variants and rank agreement

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st
from scipy.stats import spearmanr

from tracehound.analyse.rank import VARIANTS, pagerank, pagerank_all, spearman
from tests.properties.test_property_13_pagerank_networkx import (
    ITERATIONS,
    TOLERANCE,
    citation_graphs,
    load,
    reference,
    scores,
    temp_store,
)

COLUMNS = {"main": "pagerank", "d50": "pagerank_d50", "d95": "pagerank_d95", "unweighted": "pagerank_unweighted"}


@settings(max_examples=100, deadline=None)
@given(graph=citation_graphs())
def test_variants_match_networkx_and_leave_main_unchanged(graph):
    """Each variant matches networkx with its own damping and weighting; main is the same with or without
    the variants; agreement covers d50, d95 and unweighted at both levels (Requirements 45.1, 45.2, 45.3)."""
    with temp_store() as store:
        load(store, graph)
        pagerank(store, max_iterations=ITERATIONS, tolerance=TOLERANCE)
        main_alone = scores(store)
        results, agreement, warnings = pagerank_all(store, max_iterations=ITERATIONS, tolerance=TOLERANCE)
        got = {name: scores(store, column) for name, column in COLUMNS.items()}
    assert warnings == []
    assert all(r.converged for r in results.values())
    assert list(results) == [v.name for v in VARIANTS]
    for key, value in main_alone.items():
        assert abs(got["main"][key] - value) <= 1e-12
    for v in VARIANTS:
        expected = reference(graph, damping=v.damping, weighted=v.weighted)
        assert set(got[v.name]) == set(expected)
        for key, value in expected.items():
            assert abs(got[v.name][key] - value) <= 1e-6, (v.name, key)
    assert [(a.variant, a.level) for a in agreement] == [
        (name, level) for name in ("d50", "d95", "unweighted") for level in ("sources", "documents")]
    for a in agreement:
        assert a.spearman is None or -1.0 <= a.spearman <= 1.0


_VALUES = st.lists(st.sampled_from([0.0, 0.1, 0.25, 0.5, 1.0]) | st.floats(0, 1, allow_nan=False),
                   max_size=12)


@settings(max_examples=100)
@given(data=st.data())
def test_spearman_bounds_symmetry_and_none_cases(data):
    """Spearman is None for fewer than three pairs or a constant side, otherwise in [-1, 1], symmetric and
    equal to scipy's tie-averaged value (Requirement 45.2)."""
    xs = data.draw(_VALUES)
    ys = data.draw(st.lists(st.floats(0, 1, allow_nan=False), min_size=len(xs), max_size=len(xs)))
    value = spearman(xs, ys)
    assert value == spearman(ys, xs)
    if len(xs) < 3 or len(set(xs)) < 2 or len(set(ys)) < 2:
        assert value is None
        return
    assert -1.0 <= value <= 1.0
    assert abs(value - float(spearmanr(xs, ys).statistic)) <= 1e-9
