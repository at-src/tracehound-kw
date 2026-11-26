"""``skill`` printing and installation (Requirements 35.1, 35.5, 36.1-36.9, design Property 37)."""

from __future__ import annotations

import json

from tracehound.cli import main
from tracehound.errors import ExitCode
from tracehound.skill.install import SKILL_FILES, skill_text


def _cli(capsys, *argv):
    code = main(["--json", *argv])
    return code, json.loads(capsys.readouterr().out)["result"]


def test_print_lists_every_skill_file(capsys):
    """Requirement 36.2: the packaged files are printed."""
    code, result = _cli(capsys, "skill", "--print")
    assert code == ExitCode.OK and sorted(result["files"]) == sorted(SKILL_FILES)


def test_install_writes_only_where_agents_were_detected(tmp_path, monkeypatch, capsys):
    """Requirements 36.1, 36.3-36.5 (Property 37): no agent is USAGE with nothing written; a detected agent gets the
    files in its folder only; differing files are kept without --force."""
    monkeypatch.chdir(tmp_path)
    code, _ = _cli(capsys, "skill", "--install")
    assert code == ExitCode.USAGE and list(tmp_path.iterdir()) == []
    (tmp_path / ".claude").mkdir()
    code, result = _cli(capsys, "skill", "--install")
    folder = tmp_path / ".claude" / "skills" / "tracehound"
    assert code == ExitCode.OK and len(result["written"]) == len(SKILL_FILES)
    assert sorted(p.name for p in folder.iterdir()) == sorted(SKILL_FILES)
    assert {p.relative_to(tmp_path).parts[0] for p in tmp_path.rglob("*") if p.is_file()} == {".claude"}
    (folder / "SKILL.md").write_text("mine", encoding="utf-8")
    _, result = _cli(capsys, "skill", "--install")
    assert len(result["skipped"]) == 1 and len(result["unchanged"]) == len(SKILL_FILES) - 1
    _, result = _cli(capsys, "skill", "--install", "--force")
    assert len(result["written"]) == 1


def test_mcp_instructions_are_stdio_read_only_without_credentials():
    """Requirements 35.5, 49.17: stdio and read-only only, no credential in any file."""
    text = skill_text("graph-queries.md")
    assert "--mcp stdio" in text and "--read-only" in text
    for name in SKILL_FILES:
        lowered = skill_text(name).lower()
        assert "auth-token" not in lowered and "api_key" not in lowered and "password" not in lowered