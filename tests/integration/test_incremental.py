"""Adapter isolation and update, diff and compare over the whole pipeline (Requirements 5.6, 5.8, 32.4, 32.7,
33.7, 47.1; design Property 28)."""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

import pytest

from tests.integration.test_pipeline_fake import PROFILE_TOML, RECORDS, STATEMENT_CONFIG, stub  # noqa: F401
from tracehound.cli import main
from tracehound.errors import ExitCode

pytestmark = pytest.mark.integration
SRC = Path(__file__).resolve().parents[2] / "src" / "tracehound"


def test_the_core_imports_no_adapter_module():
    """Property 28: outside tracehound/adapters, modules import only adapters.base."""
    found = []
    for path in SRC.rglob("*.py"):
        if path.parent.name == "adapters":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            for name in names:
                if name.startswith("tracehound.adapters.") and name not in ("tracehound.adapters.base",) \
                        and not name.startswith("tracehound.adapters.base."):
                    found.append(f"{path.relative_to(SRC)}: {name}")
    assert found == []


def _tree(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def test_update_diff_and_compare_through_the_cli(tmp_path, monkeypatch, capsys, stub):  # noqa: F811
    """A second set of documents switched on between generations shows in diff; an update with nothing new gives an
    empty diff; compare leaves both run folders byte for byte unchanged."""
    sources = tmp_path / "sources"
    sources.mkdir()
    for key in ("alpha", "beta"):
        (sources / f"{key}.toml").write_text(PROFILE_TOML.format(key=key), encoding="utf-8")
    (tmp_path / "base.toml").write_text(STATEMENT_CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"

    def cli(*argv: str) -> dict:
        code = main(["--json", "--runs-dir", str(runs), *argv])
        envelope = json.loads(capsys.readouterr().out)
        assert code == ExitCode.OK, (argv, envelope)
        return envelope["result"]

    def init(name: str) -> None:
        cli("init", name, "--from-config", str(tmp_path / "base.toml"), "--adapter", "fake", "--topic", "t",
            "--subject", "Harbour Board", "--start", "2025-03-01", "--end", "2025-03-31", "--sources", "alpha,beta")

    stub.load(RECORDS[:1])
    init("a")
    cli("run", "a", "--offline")
    stub.load(RECORDS)
    cli("update", "a", "--offline")
    first = cli("diff", "a")
    assert first["changed"] and [d["url"] for d in first["new_documents"]] == ["https://beta.test/n/1"]
    cli("update", "a", "--offline")
    assert cli("diff", "a")["changed"] is False
    init("b")
    cli("run", "b", "--offline")
    before = {n: _tree(runs / n) for n in ("a", "b")}
    cli("compare", "a", "b", "--page")
    assert {n: _tree(runs / n) for n in ("a", "b")} == before