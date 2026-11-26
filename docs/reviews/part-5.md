# Part 5 review: Coverage analysis

Reviewed by the project's `reviewer` agent against `.kiro/specs/tracehound/` (tasks 5.1 to 5.14) and `.kiro/steering/`, including `report-writing.md` and `cypher.md`.

**Suites at review time:** default 881 passed, integration 6 passed. No Critical or High findings.

## Findings and resolution

| Severity | Finding | Resolution | Commit |
|---|---|---|---|
| Medium | First reporter could pick a carrier dated a later local day when the window's timezone differs from UTC; same flaw in the event split | First timestamp taken only over carriers on the earliest local date | `8a949b7` |
| Medium | `tone_agreement.cypher` from the design's query table was missing | Query and wrapper added | `8a949b7` |
| Medium | Statement nodes from removed configuration entries stayed and produced figures; `statements` stayed in `analyses_ran` | Unconfigured statements and their mentions are removed; a stage's reported analyses replace its earlier ones | `ecbeca0`, `ecb96df` |
| Medium | Tone and framing columns appeared for analyses that did not run | Wrappers leave them out | `ecbeca0` |
| Low | Loaded words counted once per word per sentence instead of every match | Every word-bounded match counted | `15de002` |
| Low | Requirement numbers in some docstrings were wrong | Corrected | `15de002` |
| Low | The two-region check used limited rows | Uses an unlimited query | `ecbeca0` |
| Risk | Denial cues matched anywhere in the sentence; "dismissed" was ambiguous | A cue counts only with the subject or claim words in the sentence; "dismissed" removed | `15de002` |
| Risk | A new main review sample after a held-out sample could break disjointness | Refused with USAGE | `15de002` |
| Risk | A source with an empty region was not grouped as unknown | Empty regions grouped as unknown | `8a949b7` |
| Low | `tasks.md` still said property tests run 100 examples | Updated to the testing rules the user approved: 3 by default, 100 in full runs | spec commit |

## Open

- One carrying sentence is a review unit in each framing family; reviewers should mark each family on its own rule.
- `later_statements` rows with no measurable carrier after the statement date are left out.

**Final suites:** default 897 passed, integration 6 passed.