"""The core imports no module under ``tracehound.adapters`` other than ``base``."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

_SCRIPT = """
import contextlib, io, json, sys
from tracehound import cli
with contextlib.redirect_stdout(io.StringIO()):
    cli.main(["--json", sys.argv[1]])
print(json.dumps(sorted(m for m in sys.modules if m.startswith("tracehound.adapters"))))
"""


def _adapter_modules_after(command: str) -> list[str]:
    done = subprocess.run([sys.executable, "-c", _SCRIPT, command], cwd=ROOT, capture_output=True,
                          text=True, timeout=120, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_cli_imports_only_the_adapter_base_module():
    """Importing the CLI and running a subcommand imports only ``tracehound.adapters.base`` (Requirements 5.6, 5.8)."""
    for command in ("adapters", "sources"):
        assert _adapter_modules_after(command) == ["tracehound.adapters", "tracehound.adapters.base"], command
