"""``diff`` between generations (Requirements 33.1-33.11, design Properties 29 and 40)."""

from __future__ import annotations

from tests.integration.test_pipeline_fake import RECORDS, stub  # noqa: F401
from tests.unit.test_update import finished  # noqa: F401
from tracehound.errors import ExitCode


def test_diff_needs_a_previous_generation(finished):  # noqa: F811
    """Requirement 33.6: no previous generation is USAGE."""
    _, cli = finished
    cli("diff", "demo", expect=ExitCode.USAGE)


def test_diff_after_an_update_with_nothing_new_is_empty_and_deterministic(finished):  # noqa: F811
    """Requirements 32.7, 33.4, 33.7, 33.11: nothing changed gives empty lists, and the same file twice."""
    run_dir, cli = finished
    cli("update", "demo", "--offline")
    first = cli("diff", "demo")["result"]
    assert first["changed"] is False and all(v == 0 for v in first["counts"].values())
    path = run_dir / "diff" / "g0001-g0002.json"
    content = path.read_bytes()
    cli("diff", "demo")
    assert path.read_bytes() == content


def test_diff_lists_new_documents_sorted_by_id(finished, stub):  # noqa: F811
    """Requirements 33.2, 33.3: a new document is listed with its source, date, headline and url."""
    run_dir, cli = finished
    stub.load([*RECORDS, RECORDS[0].__class__("beta", "https://beta.test/n/2", "Harbour Board sets pier date",
                                              "2025-03-05", "The Harbour Board set a date. " + "x y " * 80,
                                              summary="A date for the pier.")])
    cli("update", "demo", "--offline")
    result = cli("diff", "demo", "--limit", "5")["result"]
    assert result["changed"] is True
    assert [d["url"] for d in result["new_documents"]] == ["https://beta.test/n/2"]
    assert result["new_documents"][0]["source"] == "beta"
    cli("diff", "demo", "--against", "2", expect=ExitCode.USAGE)