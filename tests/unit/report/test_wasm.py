"""Licence check and bundling of the Relate WebAssembly build (Requirements 30.1-30.10)."""

from __future__ import annotations

import json

import pytest

from tracehound.report import wasm

APACHE = "                                 Apache License\n                           Version 2.0, January 2004\n"


def _package(root, *, licence="Apache-2.0", licence_text=APACHE, notices="# Third-party notices\n\nserde: MIT\n"):
    root.mkdir(parents=True)
    manifest = {"name": "@relate/relate-wasm", "version": "9.9.9"}
    if licence is not None:
        manifest["license"] = licence
    (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "relate.js").write_bytes(b"export default async function init() {}\n")
    (root / "relate_bg.wasm").write_bytes(b"\x00asm\x01\x00\x00\x00" + bytes(range(256)))
    (root / "trap.js").write_bytes(b"export function isWasmTrap() { return false; }\n")
    (root / "snippets" / "relate-wasm-abc" / "js").mkdir(parents=True)
    (root / "snippets" / "relate-wasm-abc" / "js" / "opfs.js").write_bytes(b"export const opfs = 1;\n")
    (root / "README.md").write_text("readme", encoding="utf-8")
    if licence_text is not None:
        (root / "LICENSE").write_text(licence_text, encoding="utf-8")
    if notices is not None:
        (root / "THIRDPARTY-NOTICES.md").write_text(notices, encoding="utf-8")
    return root


def test_apache_package_with_notices_passes_and_copies_byte_identical(tmp_path):
    """An Apache-2.0 package with its licence text, notices and engine files passes, and its files are copied
    byte-identical; files the explorer does not need are not copied (Requirements 30.1-30.10)."""
    package = _package(tmp_path / "pkg")
    vendor = tmp_path / "site" / "vendor" / "relate"
    result = wasm.bundle(package, vendor)
    assert result.ok, result.failures
    assert result.licence == "Apache-2.0" and result.notices_file == "THIRDPARTY-NOTICES.md"
    copied = sorted(p.relative_to(vendor).as_posix() for p in vendor.rglob("*") if p.is_file())
    assert copied == sorted(["relate.js", "relate_bg.wasm", "trap.js", "snippets/relate-wasm-abc/js/opfs.js",
                             "LICENSE", "THIRDPARTY-NOTICES.md"])
    for rel in copied:
        assert (vendor / rel).read_bytes() == (package / rel).read_bytes()
    assert wasm.missing_engine_files(vendor) == []
    assert not [p for p in vendor.parent.iterdir() if p.name.startswith(".relate-")]


def test_package_without_licence_is_refused_and_nothing_is_copied(tmp_path):
    """A package that declares no licence and has no licence file is refused with each failed condition named,
    and nothing is copied (Requirements 30.1-30.10)."""
    package = _package(tmp_path / "pkg", licence=None, licence_text=None)
    vendor = tmp_path / "site" / "vendor" / "relate"
    result = wasm.bundle(package, vendor)
    assert not result.ok
    assert any("declares no licence" in f for f in result.failures)
    assert any("no licence file" in f for f in result.failures)
    assert not vendor.exists()
    assert wasm.main([str(package), "--vendor", str(vendor)]) == 1
    assert not vendor.exists()


@pytest.mark.parametrize(("change", "message"), [
    ({"licence": "GPL-3.0-only"}, "not on the redistribution list"),
    ({"notices": None}, "no third-party notices file"),
    ({"licence_text": "Some other text\n"}, "does not hold the text"),
])
def test_other_failed_conditions_are_reported(tmp_path, change, message):
    """A licence off the list, missing notices or a licence file of another licence fail the check
    (Requirements 30.1-30.10)."""
    result = wasm.check_package(_package(tmp_path / "pkg", **change))
    assert any(message in f for f in result.failures), result.failures


def test_missing_engine_file_fails(tmp_path):
    """A package without relate_bg.wasm fails the check (Requirements 30.1-30.10)."""
    package = _package(tmp_path / "pkg")
    (package / "relate_bg.wasm").unlink()
    assert "engine file relate_bg.wasm is missing" in wasm.check_package(package).failures


@pytest.mark.parametrize(("expression", "allowed"), [
    ("Apache-2.0", True), ("MIT", True), ("(MIT OR Apache-2.0)", True), ("MIT AND BSD-3-Clause", True),
    ("MIT AND GPL-3.0-only", False), ("GPL-3.0-only OR MIT", True), ("", False), ("UNLICENSED", False),
])
def test_licence_expressions(expression, allowed):
    """SPDX expressions pass only for licences on the redistribution list (Requirements 30.1-30.10)."""
    assert wasm.licence_allowed(expression) is allowed
