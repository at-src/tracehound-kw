"""Review samples and their scoring (Requirements 44.1-44.7)."""

from __future__ import annotations

import csv
import io
import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tracehound.analyse.review import (
    FAMILIES,
    Unit,
    build_sample,
    draw,
    recall_estimate,
    score_family,
)
from tracehound.errors import ExitCode
from tracehound.graph.interface import open_store
from tracehound.runs import graph_path
from tests.unit.analyse.test_language import make_run, news_stub  # noqa: F401  (fixture)


def units(family, hits, misses):
    return ([Unit(f"{family}:h{i:03d}", family, True, "t") for i in range(hits)]
            + [Unit(f"{family}:m{i:03d}", family, False, "t") for i in range(misses)])


@pytest.mark.parametrize("share, hits, misses, expected", [
    (10, 20, 20, (5, 5)),     # misses floor(10/2), hits the rest
    (7, 20, 20, (4, 3)),
    (10, 2, 20, (2, 5)),      # all hits when fewer; misses stay floor(share/2)
    (10, 20, 1, (5, 1)),
    (1, 5, 5, (1, 0)),
])
def test_draw_sizes(share, hits, misses, expected):
    """A family draws floor(N/2) miss candidates and the rest from hits, or all when fewer (Requirement 44.2)."""
    picked = draw(units("loaded_words", hits, misses), share, "demo", "loaded_words", "main")
    assert (sum(u.fired for u in picked), sum(not u.fired for u in picked)) == expected
    assert len({u.item_id for u in picked}) == len(picked)


def test_draw_is_seeded_and_holdout_disjoint():
    """The same run, family and kind give the same draw; another run name differs; the holdout leaves out the
    main items (Requirements 44.3, 44.4)."""
    pops = {f: units(f, 30, 30) for f in FAMILIES}
    main = build_sample(pops, 6, "demo", "main")
    assert main == build_sample(pops, 6, "demo", "main")
    assert main != build_sample(pops, 6, "other", "main")
    holdout = build_sample(pops, 6, "demo", "holdout", frozenset(u.item_id for u in main))
    assert not {u.item_id for u in main} & {u.item_id for u in holdout} and len(holdout) == len(main) == 30


@pytest.mark.parametrize("marks, hits, non_hits, precision, recall", [
    ([(True, "correct"), (True, "incorrect"), (False, "should_match"), (False, "should_not_match")], 10, 30,
     0.5, 0.5 * 10 / (0.5 * 10 + 0.5 * 30)),
    ([(True, "correct")], 10, 30, 1.0, None),                    # no marked misses
    ([(False, "should_match")], 10, 30, None, None),             # no marked hits
    ([(True, "incorrect"), (False, "should_not_match")], 10, 30, 0.0, None),   # denominator 0
    ([(True, "correct"), (False, "should_not_match")], 10, 30, 1.0, 1.0),
])
def test_score_family(marks, hits, non_hits, precision, recall):
    """Precision is correct over marked hits; recall is pH/(pH + mN) (Requirements 44.5, 44.6)."""
    scored = score_family(marks, hits, non_hits)
    assert scored["precision"] == precision
    assert scored["recall"] is None if recall is None else scored["recall"] == pytest.approx(recall)


@given(p=st.floats(0, 1), m=st.floats(0, 1), h=st.integers(0, 10_000), n=st.integers(0, 10_000))
def test_recall_estimate_bounds(p, m, h, n):
    """The recall estimate is None or within [0, 1] (Requirement 44.6)."""
    value = recall_estimate(p, m, h, n)
    assert value is None or 0.0 <= value <= 1.0


# ---------------------------------------------------------------------------
# The commands
# ---------------------------------------------------------------------------


@pytest.fixture
def lang_run(tmp_path, monkeypatch, capsys, news_stub):  # noqa: F811
    run_dir, cli = make_run(tmp_path, monkeypatch, capsys, news_stub)
    code, env = cli("language", "demo")
    assert code == ExitCode.OK, env["errors"]
    return run_dir, cli


def rows_of(path):
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))


def quality(run_dir):
    store = open_store(graph_path(run_dir), read_only=True)
    try:
        return json.loads(store.read("run_info")[0]["language_quality"] or "{}")
    finally:
        store.close()


def test_sample_files_are_byte_identical_and_holdout_needs_main(lang_run):
    """`--sample` writes the same bytes twice; `--holdout` without the main sample is USAGE and writes nothing;
    the holdout shares no item with the main sample (Requirements 44.1-44.4)."""
    run_dir, cli = lang_run
    code, env = cli("language", "demo", "--sample", "4", "--holdout")
    assert code == ExitCode.USAGE and not (run_dir / "review").exists()
    code, env = cli("language", "demo", "--sample", "4")
    assert code == ExitCode.OK, env["errors"]
    main_file = run_dir / "review" / "sample-main.csv"
    first = main_file.read_bytes()
    assert cli("language", "demo", "--sample", "4")[0] == ExitCode.OK and main_file.read_bytes() == first
    rows = rows_of(main_file)
    assert list(rows[0]) == ["item_id", "family", "fired", "text", "mark"]
    assert {r["family"] for r in rows} <= set(FAMILIES) and all(len(r["text"]) <= 400 for r in rows)
    assert len({r["item_id"] for r in rows}) == len(rows)
    code, env = cli("language", "demo", "--sample", "4", "--holdout")
    assert code == ExitCode.OK, env["errors"]
    held = rows_of(run_dir / "review" / "sample-holdout.csv")
    assert not {r["item_id"] for r in rows} & {r["item_id"] for r in held}


def _write_marked(path, rows):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=["item_id", "family", "fired", "text", "mark"], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path.write_text(buffer.getvalue(), encoding="utf-8")


def test_review_scores_and_bad_files_change_nothing(lang_run, tmp_path):
    """Marked rows are scored per family and stored under the sample kind; a bad mark, an unknown item id or a
    file not written by --sample is USAGE naming the file or row and changes nothing (Requirements 44.5-44.7)."""
    run_dir, cli = lang_run
    assert cli("language", "demo", "--sample", "6")[0] == ExitCode.OK
    rows = rows_of(run_dir / "review" / "sample-main.csv")
    for r in rows:
        r["mark"] = "correct" if r["fired"] == "yes" else "should_not_match"
    rows[-1]["mark"] = ""
    marked = tmp_path / "marked.csv"
    _write_marked(marked, rows)
    code, env = cli("language", "demo", "--review", str(marked))
    assert code == ExitCode.OK, env["errors"]
    stored = quality(run_dir)
    assert set(stored) == set(FAMILIES) and all(set(v) == {"main"} for v in stored.values())
    for family, value in stored.items():
        hits = [r for r in rows[:-1] if r["family"] == family and r["fired"] == "yes"]
        assert value["main"]["marked_hits"] == len(hits)
        assert value["main"]["precision"] == (1.0 if hits else None)

    bad_rows = [dict(rows[0], mark="maybe")]
    unknown = [dict(rows[0], item_id="loaded_words:nope:0"), *rows[1:2]]
    for name, content in (("bad.csv", bad_rows), ("unknown.csv", unknown)):
        path = tmp_path / name
        _write_marked(path, content)
        code, env = cli("language", "demo", "--review", str(path))
        assert code == ExitCode.USAGE and "row 2" in env["errors"][0]["message"] and name in env["errors"][0]["message"]
    foreign = tmp_path / "foreign.csv"
    foreign.write_text("a,b\n1,2\n", encoding="utf-8")
    code, env = cli("language", "demo", "--review", str(foreign))
    assert code == ExitCode.USAGE and "foreign.csv" in env["errors"][0]["message"]
    assert quality(run_dir) == stored


def test_main_sample_is_refused_once_a_holdout_exists(lang_run):
    """Drawing the main sample again after the holdout is USAGE and leaves review/ unchanged
    (Requirements 44.3, 44.4)."""
    run_dir, cli = lang_run
    assert cli("language", "demo", "--sample", "4")[0] == ExitCode.OK
    assert cli("language", "demo", "--sample", "4", "--holdout")[0] == ExitCode.OK
    before = {p.name: p.read_bytes() for p in (run_dir / "review").iterdir()}
    code, env = cli("language", "demo", "--sample", "6")
    assert code == ExitCode.USAGE
    assert "a held-out sample already exists; remove review/ to start again" in env["errors"][0]["message"]
    assert {p.name: p.read_bytes() for p in (run_dir / "review").iterdir()} == before


def test_review_checks_the_sample_kind_of_the_file(lang_run, tmp_path):
    """A file named as one recorded sample whose items belong to the other is USAGE and changes nothing
    (Requirement 44.7)."""
    run_dir, cli = lang_run
    assert cli("language", "demo", "--sample", "4")[0] == ExitCode.OK
    assert cli("language", "demo", "--sample", "4", "--holdout")[0] == ExitCode.OK
    rows = rows_of(run_dir / "review" / "sample-holdout.csv")
    for r in rows:
        r["mark"] = "correct" if r["fired"] == "yes" else "should_match"
    path = tmp_path / "sample-main.csv"
    _write_marked(path, rows)
    code, env = cli("language", "demo", "--review", str(path))
    assert code == ExitCode.USAGE and "sample-main.csv" in env["errors"][0]["message"]
    assert "holdout" in env["errors"][0]["message"]
    assert quality(run_dir) == {}
