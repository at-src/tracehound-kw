"""The core imports no module under ``tracehound.adapters`` other than ``base``.

Adapter modules may still be loaded, but only through the ``tracehound.adapters``
entry-point group, never by a static import in the core.
"""

from __future__ import annotations

import importlib.metadata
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


def _entry_point_modules() -> set[str]:
    return {point.module for point in importlib.metadata.entry_points(group="tracehound.adapters")}


def test_cli_imports_only_the_adapter_base_module():
    """Importing the CLI and running a subcommand imports only ``tracehound.adapters.base`` and the
    adapter modules named by registered entry points (Requirements 5.6, 5.8)."""
    allowed = {"tracehound.adapters", "tracehound.adapters.base"} | _entry_point_modules()
    for command in ("adapters", "sources"):
        modules = _adapter_modules_after(command)
        assert {"tracehound.adapters", "tracehound.adapters.base"} <= set(modules), command
        assert set(modules) <= allowed, command
