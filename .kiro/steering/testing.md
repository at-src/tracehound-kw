---
inclusion: fileMatch
fileMatchPattern: ["tests/**", "pyproject.toml"]
---

# Testing

## Tools and commands

- pytest and Hypothesis, run through the project environment: `.venv/Scripts/python -m pytest` (Windows) or `.venv/bin/python -m pytest`.
- Unit tests in `tests/unit/`, mirroring the package. Property tests in `tests/properties/`.

## Traceability

- Each property test is named after its design property and carries a comment linking it to the spec, for example `# tracehound-v1 Property 3: PageRank matches networkx`.
- Each test states the requirement it validates in its docstring.

## Property tests

- At least 100 examples each. Strategies generate only valid inputs for the property being tested.
- Properties that matter most here:
  - PageRank from the store matches networkx on random graphs, and scores sum to 1.
  - Loading the same rows twice leaves the graph unchanged.
  - A graph saved to `.rl` and reopened returns the same query results.
  - Duplicate removal applied twice gives the same result as once.
  - Report export followed by reading the JSON back gives the same figures.
- Tests that use threads or the store set `deadline=None`.

## Rules

- **No network.** Fetching, models and any paid service are faked. Integration tests that need HTTP use a local test server and are marked `integration`.
- **No real secrets** in tests or fixtures.
- **Bug fixes start with a failing test** that reproduces the bug.
- A test that fails is fixed by fixing the code, unless the test itself is wrong; in that case explain why before changing it.
- Fixtures are small, synthetic and committed under `tests/fixtures/`. They never contain copied article text from real outlets.
- A task is complete only when the full suite passes.
