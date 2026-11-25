"""Run pytest through the project environment, optionally limited to a keyword.

Usage: python .kiro/hooks/scripts/run_tests.py [keyword]
Prints a short summary. Exits 0 when the environment or tests folder does not
exist yet, so the hook stays quiet before the project is set up.
"""

import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
CANDIDATES = [
    os.path.join(ROOT, ".venv", "Scripts", "python.exe"),
    os.path.join(ROOT, ".venv", "bin", "python"),
]


def main() -> int:
    python = next((p for p in CANDIDATES if os.path.exists(p)), None)
    if python is None or not os.path.isdir(os.path.join(ROOT, "tests")):
        print("run_tests: no .venv or tests/ yet, skipped.")
        return 0
    args = [python, "-m", "pytest", "-q", "--no-header"]
    if len(sys.argv) > 1:
        args += ["-k", sys.argv[1]]
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    lines = (result.stdout + result.stderr).strip().splitlines()
    print("\n".join(lines[-25:]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
