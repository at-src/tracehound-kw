---
inclusion: fileMatch
fileMatchPattern: ["tests/**", "pyproject.toml"]
---

# Testing

## Tools and commands

- pytest and Hypothesis, run through the project environment: `.venv/Scripts/python -m pytest` (Windows) or `.venv/bin/python -m pytest`.
- Unit tests in `tests/unit/`, mirroring the package. Property tests in `tests/properties/`.

## When tests run

- Per sub-task: only the basic tests for the new code, and only those are run.
- At the end of a top-level task: one test pass over the whole task, then the full suite, a round of fixes, and the full suite again. A top-level task is complete when the full suite passes.
- Trivial steps are checked trivially (an import, `pip list`, a version check), never with a dedicated test file.

## How much to test

- Size tests to the risk. Prefer one table-driven test over many near-identical ones. Do not test the same behaviour twice because two sub-tasks touch it.
- Property tests are kept for properties where a real defect is likely or costly:
  - PageRank from the store matches networkx, and scores sum to 1 (Properties 13 and 47).
  - Loading the same rows twice leaves the graph unchanged, and upserts never downgrade a node (Properties 2 and 54).
  - A graph saved to `.rl` and reopened or snapshotted returns the same query results (Property 3).
  - Copy collapse is idempotent and order-independent (Property 9).
  - Delimiting fetched text cannot be escaped (Property 16).
  - robots.txt is followed and the access line holds in every mode (Properties 41 and 43).
  - Report export followed by reading the JSON back gives the same figures (Property 24).
- Property tests run 3 Hypothesis examples by default (the `fast` profile in `tests/conftest.py`) and 100 with `TRACEHOUND_FULL_TESTS=1` (the `full` profile). A property test sets no `max_examples` of its own, and sets `deadline=None` when it uses the store or threads. The full run is done after changes to fetching, graph writes, PageRank or export, and before release.
- Integration tests run at checkpoints and in full runs.
- Any other design property is covered by an ordinary test, or by a test shared with related sub-tasks, where it matters. A property sub-task in `tasks.md` for such a property is met that way.

## Traceability

- Each property test is named after its design property and carries a comment linking it to the spec, for example `# tracehound-v1 Property 13: PageRank matches networkx`.
- Each test states the requirement it validates in its docstring.

## Rules

- **No network.** Fetching, models and any paid service are faked. Integration tests that need HTTP use a local test server and are marked `integration`.
- **No real secrets** in tests or fixtures.
- **Bug fixes start with a failing test** that reproduces the bug.
- A test that fails is fixed by fixing the code, unless the test itself is wrong; in that case explain why before changing it.
- Fixtures are small, synthetic and committed under `tests/fixtures/`. They never contain copied article text from real outlets.
