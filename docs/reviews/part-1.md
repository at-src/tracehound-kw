# Part 1 review

Review of Part 1 (tasks 1.1 to 1.21) by the project's reviewer agent, checked against the tracehound spec and steering. Suite at the time of review: 396 passed.

## Findings

### High

- **H1.** The CLI imported `tracehound.adapters.registry`. Requirement 5.8, Property 28 and Component 1.6 allow the core to import only `adapters/base.py` from `adapters/`.
- **H2.** The design and requirements documents were edited during task 1.9 (commit 1004d75).

### Medium

- **M1.** `run_stage` opened the graph for writing before checking the stage's prerequisites (Requirements 1.6, 1.7).

### Low

- **L1.** `numpy` and `scipy` were missing from the `test` extra (Requirement 37.5).
- **L2.** The `snapshot_store` docstring was out of date.
- **L3.** The profile loader lives in `profiles.py`, while the design placed it in `config.py`.
- **L4.** `structure.md` was out of step with the tree: the location of `diff.py`, and `adapters/` entries shown as packages where the code has modules.
- **L5.** The graph tests did not mirror the package layout under `tests/unit/`.
- **L6.** Reasons for partially skipped analyses were not printed (Requirement 6.6).

### Risks

- **R1.** Upserts overwrote whole nodes rather than merging properties.
- **R2.** Source profiles were read from the current working folder.
- **R3.** `window.timezone` was not checked.
- **R4.** Some valid environment variable names are refused as key-like (names starting with `asia`, `akia` or `xox`), while long alphanumeric keys without `-` pass.
- **R5.** The stage order is a dependency graph, not a single line.
- **R6.** Property 28 is scheduled for task 7.9.

### Not verified

- Handling of a real retryable write conflict. Relate could not be made to produce one.

## Resolution

| Item | Action | Commit |
|---|---|---|
| H1 | Adapter registry moved into `adapters/base.py`; a test (`tests/unit/adapters/test_core_imports.py`) checks that the CLI imports only `adapters/base.py` from `adapters/`. | 38697d3 |
| H2 | The four edits were approved by the user before the commit. No change. | none |
| M1 | Stage prerequisites are checked before the graph is opened for writing. | 54dffb5 |
| L1 | `numpy` and `scipy` added to the `test` extra. | baeaf2f |
| L2 | `snapshot_store` docstring describes a copy of the single `.rl` file. | 5777a2e |
| L3 | Design updated to name `profiles.py` as the profile loader. | "Update spec for Part 1 review decisions" |
| L4 | `structure.md` updated to match the tree. | "Update spec for Part 1 review decisions" |
| L5 | Graph tests moved under `tests/unit/graph/`. | f180ea0 |
| L6 | Partial skip reasons are printed for stages. | 985d7d6 |
| R1 | Merge rules applied to source and document upserts; Requirement 4.16 and Property 54 added. The design's bulk-write section shows the per-row subquery that Property 54 requires. | 4515441 (code); spec text in "Update spec for Part 1 review decisions" |
| R2 | `--sources-dir` option and `[sources] dir` in `run.toml`; Requirements 2.16 to 2.18 and 14.8. Errors for a missing `sources.include` key name the run's profiles folder. | 48edc59, af5bb72 (code); spec text in "Update spec for Part 1 review decisions" |
| R3 | `window.timezone` validated with `zoneinfo`; `tzdata` declared as a runtime dependency on Windows, which has no system zone database. | 1396049, af5bb72 |
| R4 | Open. Left for review. | none |
| R5 | Open. To be confirmed with the user. | none |
| R6 | The H1 import test covers the import rule for the CLI until Property 28 is written in task 7.9. | 38697d3 |
| Not verified | Still not verified: Relate could not produce a retryable write conflict. | none |

## Final suite result

`.venv/Scripts/python -m pytest -q`: 432 passed.
