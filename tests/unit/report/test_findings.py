"""Headline findings chosen by rules (Requirements 27.5-27.7, 39.x; Property 51)."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from tracehound.config import ReportSettings
from tracehound.errors import UsageError
from tracehound.report import findings as fnd

TEXT = fnd.load_text()
RUN = {"nouns": {"document": ["story", "stories"], "source": ["outlet", "outlets"]}, "topic": "t"}
SETTINGS = ReportSettings(min_n=10, max_findings=6)


def rule(**kw) -> fnd.FindingRule:
    values = {"key": "spread", "priority": 1, "section": "first_reporter.claim_spread", "select": "first",
              "title": "first_carrier.title", "details": ("first_carrier.spread",),
              "figures": (fnd.FigureSpec("documents", count="documents", base="documents_total"),
                          fnd.FigureSpec("sources", count="sources", base="sources_total", noun="sources"))}
    values.update(kw)
    return fnd.FindingRule(**values)


def sections(rows, read_full=40, found=40):
    return {"first_reporter": {"part": "first_reporter", "query": "first_reporter", "params": {}, "rows": [],
                               "parts": {"claim_spread": {"query": "claim_spread", "params": {"limit": 5},
                                                          "rows": rows}}},
            "limits": {"part": "completeness", "query": "completeness", "params": {}, "rows": [],
                       "parts": {"completeness_totals": {"query": "completeness_totals", "params": {},
                                                         "rows": [{"read_full": read_full, "found": found}]}}}}


ROW = {"documents": 12, "documents_total": 40, "sources": 3, "sources_total": 12}


def test_figures_rounding_and_wording():
    """Shares read "12 of 40 stories (30%)" rounded half away from zero; scores take two decimals; each
    figure keeps its query, parameters, count and base (Requirements 27.5, 27.7)."""
    assert (fnd.percent(1, 8), fnd.percent(3, 8), fnd.percent(1, 3)) == (13, 38, 33)
    assert (fnd.score(0.125), fnd.score(-0.125), fnd.score(-0.001)) == ("0.13", "-0.13", "0.00")
    [finding] = fnd.choose_findings(sections([ROW]), RUN, [rule()], SETTINGS, TEXT)
    assert finding["details"] == ["The claim appears in 12 of 40 stories (30%) from 3 of 12 outlets (25%)."]
    figure = finding["figures"]["documents"]
    assert (figure["query"], figure["params"], figure["count"], figure["base"], figure["percent"]) == (
        "claim_spread", {"limit": 5}, 12, 40, 30)
    assert finding["partial_data"] is False


def test_thresholds_ties_empty_sections_and_max_findings():
    """A base below min_n (or the rule's min_base) skips the finding; a failing condition skips it; max: picks the
    first of tied rows; absent or empty sections give nothing; max_findings caps the list (Requirement 27.6)."""
    small = {**ROW, "sources_total": 9, "documents_total": 9}
    assert fnd.choose_findings(sections([small]), RUN, [rule()], SETTINGS, TEXT) == []
    assert fnd.choose_findings(sections([small]), RUN, [rule(min_base=1)], SETTINGS, TEXT)
    failing = rule(conditions=(fnd.Condition("documents", ">=", 20),))
    assert fnd.choose_findings(sections([ROW]), RUN, [failing], SETTINGS, TEXT) == []
    tied = [{**ROW, "documents": 12, "sources": 1}, {**ROW, "documents": 12, "sources": 2}]
    [first] = fnd.choose_findings(sections(tied), RUN, [rule(select="max:documents")], SETTINGS, TEXT)
    assert first["figures"]["sources"]["count"] == 1
    assert fnd.choose_findings({}, RUN, [rule()], SETTINGS, TEXT) == []
    assert fnd.choose_findings(sections([]), RUN, [rule()], SETTINGS, TEXT) == []
    many = [rule(key=f"r{i}", select="each") for i in range(3)]
    assert len(fnd.choose_findings(sections([ROW, ROW]), RUN, many, SETTINGS, TEXT)) == 6
    assert len(fnd.choose_findings(sections([ROW, ROW]), RUN, many, replace(SETTINGS, max_findings=4), TEXT)) == 4
    assert fnd.choose_findings(sections([ROW]), RUN, many, replace(SETTINGS, max_findings=0), TEXT) == []
    ordered = fnd.choose_findings(sections([ROW]), RUN, [rule(key="b", priority=1), rule(key="a", priority=1),
                                                         rule(key="c", priority=0)], SETTINGS, TEXT)
    assert [f["key"] for f in ordered] == ["c", "a", "b"]


def test_partial_data_clause():
    """When fewer than 80% of the documents found were read in full, every figure sentence says so
    (Requirement 27.7)."""
    [finding] = fnd.choose_findings(sections([ROW], read_full=31, found=40), RUN, [rule()], SETTINGS, TEXT)
    assert finding["partial_data"] is True
    assert finding["details"][0].endswith(", on partial data, with 31 of 40 stories (78%) read in full.")
    [finding] = fnd.choose_findings(sections([ROW], read_full=32, found=40), RUN, [rule()], SETTINGS, TEXT)
    assert finding["partial_data"] is False


def test_completeness_finding_carries_the_partial_clause():
    """The shipped completeness finding says the data is partial when fewer than 80% were read in full
    (Requirement 27.7)."""
    [shipped] = [r for r in fnd.load_rules(None, TEXT) if r.key == "completeness"]
    data = sections([ROW], read_full=31, found=40)
    data["limits"]["parts"]["completeness_totals"]["rows"][0].update(blocked_sources=1, sources=12)
    [finding] = fnd.choose_findings(data, RUN, [shipped], SETTINGS, TEXT)
    assert finding["partial_data"] is True
    assert finding["details"][0].endswith(", on partial data, with 31 of 40 stories (78%) read in full.")


def test_shipped_rules_and_text_hold_no_excluded_wording():
    """The shipped rules load; no template uses an excluded word, an exclamation mark or a question mark
    (Requirement 39.x)."""
    rules = fnd.load_rules(None, TEXT)
    assert [r.key for r in rules][:2] == ["first_carrier", "most_cited"] and len(rules) == 9
    for value in json.dumps(TEXT).split('"'):
        assert fnd.banned_word(value) is None and "!" not in value and "?" not in value


@pytest.mark.parametrize(("content", "where"), [
    (None, "cannot be read"),
    ("[[rules]\n", "not valid TOML"),
    ('[[rules]]\nkey = "x"\npriority = 1\nsection = "reach"\nselect = "first"\ntitle = "no.such"\n'
     'details = ["largest_reach.direct"]\n', "rule 'x': title"),
    ('[[rules]]\nkey = "x"\npriority = 1\nsection = "nowhere"\nselect = "first"\ntitle = "framing.title"\n'
     'details = ["framing.title"]\n', "rule 'x': section"),
    ('[[rules]]\nkey = "x"\npriority = 1\nsection = "reach"\nselect = "first"\ntitle = "framing.title"\n'
     'details = ["framing.title"]\nfields = { claim = "agenda" }\n', "rule 'x': fields.claim"),
])
def test_invalid_rules_file_is_refused(tmp_path, content, where):
    """A run-local rules file that cannot be read, is not TOML, names a missing template or section or holds an
    excluded word is refused with USAGE naming the file and the first failing rule and field (Requirement
    27.6; Property 51)."""
    path = tmp_path / "rules.toml"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(UsageError) as err:
        fnd.load_rules(path, TEXT)
    assert str(path) in err.value.message and where in err.value.message


def test_excluded_word_in_a_template_is_refused(tmp_path):
    """A template with an excluded word is refused when a rule uses it (Requirement 39.x)."""
    text = {**TEXT, "findings": {**TEXT["findings"], "framing.title": "A smear of claims"}}
    path = tmp_path / "rules.toml"
    path.write_text('[[rules]]\nkey = "x"\npriority = 1\nsection = "reach"\nselect = "first"\n'
                    'title = "framing.title"\ndetails = ["largest_reach.direct"]\n'
                    'figures.direct = { count = "direct", base = "others" }\n', encoding="utf-8")
    with pytest.raises(UsageError) as err:
        fnd.load_rules(path, text)
    assert "smear" in err.value.message and "rule 'x': title" in err.value.message


def test_pagerank_finding_states_its_base():
    """The PageRank finding names how many outlets were ranked, in the run's nouns (Requirements 27.5, 39.5)."""
    [shipped] = [r for r in fnd.load_rules(None, TEXT) if r.key == "pagerank_leader"]
    data = {"ranking": {"part": "source_ranking", "query": "source_ranking", "params": {},
                        "rows": [{"name": "Alpha", "total": 0.5, "ranked": 3}], "parts": {}}}
    [finding] = fnd.choose_findings(data, RUN, [shipped], SETTINGS, TEXT)
    assert finding["title"] == "The leading outlet by PageRank"
    assert finding["details"][0] == "Alpha has the highest PageRank total, 0.50, among 3 ranked outlets."
