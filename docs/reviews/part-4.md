# Part 4 review: Model steps and credit resolution

Reviewed by the project's `reviewer` agent against `.kiro/specs/tracehound/` (tasks 4.1 to 4.15) and `.kiro/steering/`, including `model-prompts.md` and `security.md`.

**Suite at review time:** 806 passed, 1 failed.

The safety checks found no problem: approval is checked before any request reaches a provider, `--plan` makes no call, the HTTP key is never written or echoed, fetched text reaches a model only inside the delimited block, and nothing is written to the graph while agent requests are pending.

## Findings and resolution

| Severity | Finding | Resolution | Commit |
|---|---|---|---|
| Critical | The snapshot property test had no parameters for `credit_candidates`, so the suite failed | Parameter sets added for every new read query | `764e4b5` |
| High | `run_stage` rewrote `manifest.json` after the stage body, so claims usage was lost | The stage record is merged into the current manifest | `4a496ae` |
| High | Claim groups whose naming failed were never sent again | Failed groups are resent on the next run | `7048812` |
| Medium | A model attempt that failed with a call error was not fully logged | Every attempt writes its prompt and inputs | `7048812` |
| Medium | No cumulative token or failed-batch totals on the Run node | Cumulative and per-generation totals in the Run node and the manifest | `7048812`, `4871a09` |
| Medium | `paid = false` with a non-loopback host was accepted in `run.toml` | Rejected when the run configuration is loaded | `4903efc` |
| Medium | The claims AWAITING_MODEL result lacked the structured pending list | Same structure as tone | `7048812` |
| Medium | Request ids carried no content hash, so changed batches could reuse old agent answers | Ids include a hash of the request content | `7048812` |
| Medium | A resolved credit replaced earlier sentence indexes on the same edge | Indexes are merged | `50338cb` |
| Low | Tone user instruction text lived in Python | Moved to prompt files | `7048812` |
| Low | Single-document groups were not counted as unnamed | Counted; `claims_unnamed_groups` added to `run_info` | `7048812`, `4871a09` |
| Risk | `resolve` recorded `statements` as run before that analysis exists | An analysis is recorded only when its stage body reports it ran | `0339747` |
| Risk | A rejected agent answer blocked the resend of a failed request | The rejected answer is kept aside and the agent is asked again | `21ad7cd` |
| Gap | No end-to-end test of the model pipeline | Integration test: init, collect, cite, claims, resolve, tone and rank with the fake provider | `b21f2ca` |

## Open

- `tone_scores` stores `-99` for a rater whose batch failed; export translates it to an absent score.
- Same-day ordering in `credit_candidates` compares local dates with UTC timestamps as text, as the spec states; windows outside UTC may order same-day documents differently.
- `tasks.md` task 4.9 says claim keys derive from group ids; the code follows the requirement and hashes the normalised label.

**Final suite:** 820 passed.