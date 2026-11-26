"""``compare`` of finished runs (Requirements 47.1-47.6, design Property 53)."""

from __future__ import annotations

import hashlib

from tests.integration.test_pipeline_fake import stub  # noqa: F401
from tests.unit.test_update import finished  # noqa: F401
from tracehound.errors import ExitCode


def _tree(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def test_compare_is_read_only_and_deterministic(finished, tmp_path):  # noqa: F811
    """Requirements 47.1, 47.2, 47.5: run folders unchanged, the same comparison.json twice, the page written."""
    run_dir, cli = finished
    cli("init", "other", "--from-config", str(tmp_path / "base.toml"), "--adapter", "fake", "--topic", "t",
        "--subject", "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha")
    cli("run", "other", "--offline")
    runs = run_dir.parent
    before = {name: _tree(runs / name) for name in ("demo", "other")}
    result = cli("compare", "demo", "other", "--page", "--min-n", "2")["result"]
    out = runs / "compare" / "demo+other"
    first = (out / "comparison.json").read_bytes()
    cli("compare", "other", "demo", "--page", "--min-n", "2")
    assert (out / "comparison.json").read_bytes() == first
    assert {name: _tree(runs / name) for name in ("demo", "other")} == before
    assert (out / "comparison.html").is_file() and (out / "data.js").is_file()
    assert [r["run"] for r in result["runs"]] == ["demo", "other"]
    assert any(c["code"] == "sources_not_in_every_run" and c["sources"] == ["beta"] for c in result["caveats"])
    assert result["comparable"]["tone"] is True
    assert result["small_cells"] and all(c["base"] < 2 for c in result["small_cells"])


def test_compare_refusals(finished):  # noqa: F811
    """Requirement 47.4: fewer than two runs, a missing run, a bad option or an output inside a run are USAGE."""
    run_dir, cli = finished
    cli("compare", "demo", expect=ExitCode.USAGE)
    cli("compare", "demo", "missing", expect=ExitCode.USAGE)
    cli("compare", "demo", "demo", expect=ExitCode.USAGE)
    cli("compare", "demo", "missing", "--align", "sideways", expect=ExitCode.USAGE)
    cli("compare", "demo", "missing", "--out", str(run_dir / "x"), expect=ExitCode.USAGE)
    assert not (run_dir.parent / "compare").exists()