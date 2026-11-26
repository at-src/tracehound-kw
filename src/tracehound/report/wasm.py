"""Licence check and bundling of Relate's WebAssembly build for the explorer (Requirements 30.1-30.10).

Release builds run ``python -m tracehound.report.wasm <package dir>`` on an
unpacked ``@relate/relate-wasm`` package. The check passes only when

- ``package.json`` declares a licence on ``REDISTRIBUTABLE`` (an SPDX
  expression with ``OR`` passes when one alternative is on the list; with
  ``AND`` every part must be);
- the package holds a readable licence file whose text matches that licence;
- the package holds a readable third-party notices file;
- every engine file in ``ENGINE_FILES`` is present and ``snippets/`` holds
  at least one file.

On success the engine files, the licence file and the notices file are
copied byte-identical into ``site/vendor/relate/`` (through a temporary
folder, so a failed copy leaves the previous folder as it was). On failure
nothing is copied and each failed condition is reported.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from tracehound.errors import ExitCode

VENDOR_DIR = Path(__file__).resolve().parent / "site" / "vendor" / "relate"
VENDOR_PATH = "vendor/relate"          # the same folder inside a report folder

REDISTRIBUTABLE = ("Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause")
ENGINE_FILES = ("relate.js", "relate_bg.wasm", "trap.js")
SNIPPETS_DIR = "snippets"
LICENCE_NAMES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "LICENCE.md", "LICENCE.txt")
NOTICE_NAMES = ("THIRDPARTY-NOTICES.md", "THIRD-PARTY-NOTICES.md", "THIRD_PARTY_NOTICES.md", "NOTICE",
                "NOTICE.md", "NOTICE.txt")

# A phrase each licence's text contains, to check the licence file is the declared licence.
LICENCE_MARKERS = {
    "Apache-2.0": "Apache License",
    "MIT": "Permission is hereby granted",
    "BSD-2-Clause": "Redistribution and use",
    "BSD-3-Clause": "Redistribution and use",
}


@dataclass
class WasmCheck:
    """The result of checking one package folder."""

    package: str
    licence: str | None = None
    version: str | None = None
    licence_file: str | None = None
    notices_file: str | None = None
    files: list[str] = field(default_factory=list)     # package-relative paths that would be copied
    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures

    def as_dict(self) -> dict[str, object]:
        return {"package": self.package, "ok": self.ok, "licence": self.licence, "version": self.version,
                "licence_file": self.licence_file, "notices_file": self.notices_file, "files": list(self.files),
                "failures": list(self.failures)}


def licence_allowed(expression: str) -> bool:
    """Whether an SPDX licence expression permits redistribution under ``REDISTRIBUTABLE``."""
    text = expression.strip().strip("()").strip()
    if not text:
        return False
    if re.search(r"\s+OR\s+", text):
        return any(licence_allowed(part) for part in re.split(r"\s+OR\s+", text))
    if re.search(r"\s+AND\s+", text):
        return all(licence_allowed(part) for part in re.split(r"\s+AND\s+", text))
    return text in REDISTRIBUTABLE


def _readable(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return text if text.strip() else None


def _first(root: Path, names: tuple[str, ...]) -> Path | None:
    for name in names:
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def check_package(package_dir: Path) -> WasmCheck:
    """Check one unpacked package folder; nothing is written."""
    root = Path(package_dir)
    result = WasmCheck(package=root.as_posix())
    if not root.is_dir():
        result.failures.append(f"package folder {root.as_posix()} does not exist")
        return result

    manifest = _readable(root / "package.json")
    data: object = None
    if manifest is None:
        result.failures.append("package.json is missing or unreadable")
    else:
        try:
            data = json.loads(manifest)
        except json.JSONDecodeError as exc:
            result.failures.append(f"package.json is not valid JSON: {exc}")
    if isinstance(data, dict):
        result.version = data.get("version") if isinstance(data.get("version"), str) else None
        declared = data.get("license")
        if isinstance(declared, str) and declared.strip():
            result.licence = declared.strip()
            if not licence_allowed(result.licence):
                result.failures.append(f"licence {result.licence!r} is not on the redistribution list "
                                       f"({', '.join(REDISTRIBUTABLE)})")
        else:
            result.failures.append("package.json declares no licence")

    licence_path = _first(root, LICENCE_NAMES)
    licence_text = _readable(licence_path) if licence_path else None
    if licence_path is None:
        result.failures.append(f"no licence file ({', '.join(LICENCE_NAMES)})")
    elif licence_text is None:
        result.failures.append(f"licence file {licence_path.name} is empty or unreadable")
    else:
        result.licence_file = licence_path.name
        if result.licence and licence_allowed(result.licence):
            names = [n for n in REDISTRIBUTABLE if n in result.licence]
            if not any(LICENCE_MARKERS[n] in licence_text for n in names):
                result.failures.append(f"licence file {licence_path.name} does not hold the text of "
                                       f"{result.licence}")

    notices_path = _first(root, NOTICE_NAMES)
    if notices_path is None:
        result.failures.append(f"no third-party notices file ({', '.join(NOTICE_NAMES)})")
    elif _readable(notices_path) is None:
        result.failures.append(f"notices file {notices_path.name} is empty or unreadable")
    else:
        result.notices_file = notices_path.name

    files = []
    for name in ENGINE_FILES:
        if (root / name).is_file():
            files.append(name)
        else:
            result.failures.append(f"engine file {name} is missing")
    snippets = root / SNIPPETS_DIR
    snippet_files = sorted(p.relative_to(root).as_posix() for p in snippets.rglob("*") if p.is_file()) \
        if snippets.is_dir() else []
    if not snippet_files:
        result.failures.append(f"{SNIPPETS_DIR}/ is missing or empty")
    files.extend(snippet_files)
    files.extend(n for n in (result.licence_file, result.notices_file) if n)
    result.files = files
    return result


def bundle(package_dir: Path, vendor_dir: Path = VENDOR_DIR) -> WasmCheck:
    """Check ``package_dir`` and, when it passes, copy its files byte-identical into ``vendor_dir``."""
    result = check_package(package_dir)
    if not result.ok:
        return result
    root = Path(package_dir)
    vendor_dir = Path(vendor_dir)
    vendor_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".relate-", dir=vendor_dir.parent))
    try:
        for rel in result.files:
            target = staging / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / rel, target)
        if vendor_dir.exists():
            shutil.rmtree(vendor_dir)
        staging.replace(vendor_dir)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return result


def missing_engine_files(folder: Path) -> list[str]:
    """The engine files the explorer needs that ``folder`` (a ``vendor/relate`` folder) lacks."""
    folder = Path(folder)
    missing = [name for name in ENGINE_FILES if not (folder / name).is_file()]
    snippets = folder / SNIPPETS_DIR
    if not (snippets.is_dir() and any(p.is_file() for p in snippets.rglob("*"))):
        missing.append(SNIPPETS_DIR + "/")
    return missing


def main(argv: list[str] | None = None) -> int:
    """``python -m tracehound.report.wasm <package dir> [--vendor DIR] [--json]``: check and bundle."""
    parser = argparse.ArgumentParser(prog="python -m tracehound.report.wasm",
                                     description="Check the Relate WebAssembly package's licence and files and "
                                                 "copy them into the report template.")
    parser.add_argument("package", type=Path, help="unpacked package folder (holds package.json)")
    parser.add_argument("--vendor", type=Path, default=VENDOR_DIR, help="target folder (default: site/vendor/relate)")
    parser.add_argument("--check", action="store_true", help="check only; copy nothing")
    parser.add_argument("--json", action="store_true", help="print the result as one JSON object")
    args = parser.parse_args(argv)
    result = check_package(args.package) if args.check else bundle(args.package, args.vendor)
    if args.json:
        sys.stdout.write(json.dumps(result.as_dict(), sort_keys=True) + "\n")
    elif result.ok:
        action = "checked" if args.check else f"copied {len(result.files)} files to {Path(args.vendor).as_posix()}"
        sys.stdout.write(f"relate-wasm {result.version or ''} licence {result.licence}: {action}\n")
    else:
        for failure in result.failures:
            sys.stderr.write(f"wasm: {failure}\n")
        sys.stderr.write("wasm: nothing copied\n")
    return int(ExitCode.OK if result.ok else ExitCode.ERROR)


__all__ = ["ENGINE_FILES", "REDISTRIBUTABLE", "VENDOR_DIR", "VENDOR_PATH", "WasmCheck", "bundle", "check_package",
           "licence_allowed", "missing_engine_files"]


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
