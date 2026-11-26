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


_COLLECT_SCRIPT = """
import contextlib, importlib.metadata, io, json, os, sys
sys.path.insert(0, sys.argv[1])
os.chdir(sys.argv[2])
from tracehound import cli
from tracehound.adapters import base
point = importlib.metadata.EntryPoint(name="fake", value="tests.fakes.adapter:FakeAdapter",
                                      group=base.ENTRY_POINT_GROUP)
base._current = base.load_registry([point])
os.makedirs("sources", exist_ok=True)
with open(os.path.join("sources", "alpha.toml"), "w", encoding="utf-8") as fh:
    fh.write('key = "alpha"\\nname = "alpha"\\nadapter = "fake"\\nkind = "desk"\\n'
             'domains = ["alpha.test"]\\n\\n[access]\\nstatus = "open"\\n')
codes = []
with contextlib.redirect_stdout(io.StringIO()):
    codes.append(cli.main(["--json", "--runs-dir", "runs", "init", "demo", "--adapter", "fake", "--topic", "t",
                           "--subject", "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31",
                           "--sources", "alpha"]))
    codes.append(cli.main(["--json", "--runs-dir", "runs", "collect", "demo", "--offline",
                           "--seed", "https://alpha.test/n/1"]))
print(json.dumps({"codes": [int(c) for c in codes],
                  "modules": sorted(m for m in sys.modules if m.startswith("tracehound.adapters"))}))
"""


def test_collect_on_a_fake_run_imports_no_adapter_module_but_base(tmp_path):
    """Running ``collect`` (with a seed) on a fake-adapter run loads no adapter module other than
    ``base``: seed reading stays behind the adapter interface (Requirements 5.6, 5.8)."""
    done = subprocess.run([sys.executable, "-c", _COLLECT_SCRIPT, str(ROOT), str(tmp_path)], cwd=ROOT,
                          capture_output=True, text=True, timeout=120, check=True)
    data = json.loads(done.stdout.strip().splitlines()[-1])
    assert data["codes"][0] == 0, done.stderr
    assert set(data["modules"]) == {"tracehound.adapters", "tracehound.adapters.base"}


def test_collect_driver_names_no_domain():
    """``collect/run.py`` holds no ``"news"`` string literal in code (Requirement 5.6)."""
    import ast  # noqa: PLC0415
    tree = ast.parse((ROOT / "src" / "tracehound" / "collect" / "run.py").read_text(encoding="utf-8"))
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  and node.body and isinstance(node.body[0], ast.Expr)
                  and isinstance(node.body[0].value, ast.Constant)}
    literals = [node.value for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings]
    assert not [s for s in literals if "news" in s.lower()]


def test_cli_imports_only_the_adapter_base_module():
    """Importing the CLI and running a subcommand imports only ``tracehound.adapters.base`` and the
    adapter modules named by registered entry points (Requirements 5.6, 5.8)."""
    allowed = {"tracehound.adapters", "tracehound.adapters.base"} | _entry_point_modules()
    for command in ("adapters", "sources"):
        modules = _adapter_modules_after(command)
        assert {"tracehound.adapters", "tracehound.adapters.base"} <= set(modules), command
        assert set(modules) <= allowed, command
