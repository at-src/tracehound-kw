"""The Kiro Power in ``power/`` carries the same instructions and steering as the packaged agent skill."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "src" / "tracehound" / "skill"
POWER = ROOT / "power"


def test_power_manifest_names_tracehound():
    manifest = json.loads((POWER / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "tracehound"
    assert manifest["description"] and manifest["keywords"]


def test_power_steering_matches_skill_files():
    for name in ("model-steps.md", "graph-queries.md", "reporting.md"):
        assert (POWER / "dev.kiro" / "steering" / name).read_text(encoding="utf-8") == (SKILL / name).read_text(encoding="utf-8")


def test_power_instructions_hold_the_skill_body():
    skill = (SKILL / "SKILL.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    body = skill[skill.index("---", 3) + 3:].strip()
    instructions = (POWER / "dev.kiro" / "INSTRUCTIONS.md").read_text(encoding="utf-8")
    assert instructions.startswith(body)
    for name in ("model-steps.md", "graph-queries.md", "reporting.md"):
        assert f"steering/{name}" in instructions