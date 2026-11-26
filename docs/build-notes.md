# Build notes

State of the build, the decisions behind it, and how the remaining parts are run.

## Where the build stands

- Done: Parts 1 to 6 and Part 10 (full local text, reader pages, Relate-native search). Last commit before these notes: `e391c51`.
- Suites: default `.venv/Scripts/python -m pytest -q` 1071 passed, 1 skipped; integration `-m integration` 9 passed.
- Left, in order: Part 7 (update, diff, compare), Part 8 (papers adapter on OpenAlex), a new part for further adapters (court rulings through CourtListener with a user-supplied token, blog/newsletter/press-office source kinds, Wikipedia references; outline in `.kiro/specs/more-adapters/requirements.md`, needs design and tasks first), then Part 9 (agent skill, Relate MCP instructions, `skill --install`, two finished examples).

## How the build is run

- `.kiro/steering/orchestration.md`: the orchestrator reads the spec and writes short briefs; sub-agents build from the brief only and report in five lines.
- Related sub-tasks go to one batch; batches on different files run in parallel; every agent re-reads `cli.py` before editing its one line in `BUILTIN_COMMAND_MODULES`.
- Tests (`.kiro/steering/testing.md`): property tests run 3 examples by default; 100 examples (`TRACEHOUND_FULL_TESTS=1`) only once before release. Integration tests run at checkpoints.
- One reviewer per part; fix only Critical and High at the checkpoint; list the rest in the part's review report. `neutrality-checker` runs once more, on the finished example reports.
- The post-task hook runs the suite only when a checkpoint finishes and logs to `scratch/hook-runs.log`.
- Commit after each batch, files named one by one, plain imperative messages. Commit `tasks.md` and `tasks.meta.json` at the end of each part.

## Decisions already made

- robots.txt is always followed. The archive fallback is opt-in, off by default, for 404, 410, 5xx and timeouts only; 403, paywall, login and bot checks are never read from an archive.
- An unreachable robots.txt blocks the host for the run.
- Full article text and subject sentences are stored locally (Text and Sentence nodes). The report shows headlines, summaries of `report.summary_words` words and a local reader page per document; `export --excerpts N` writes an optional trimmed copy. tracehound publishes nothing itself.
- Claim grouping and `search` use Relate's vector and full-text indexes. Relate vector `SEARCH` is exact; scores are (1 + cosine) / 2.
- `export` and `report` open the graph read-only and record their analyses in `manifest.json`.
- `run` skips a finished stage only when no earlier stage finished after it, and reruns partial stages.
- The Relate WASM build (`@relate/relate-wasm` 1.3.0, Apache-2.0) is vendored in `report/site/vendor/relate/` with LICENSE and notices from the v1.3.0 release; `SOURCE.md` records each file.
- No spec, code or commit names any hackathon.

## Not yet checked

- The report site's JavaScript has not been opened in a browser.
- `similar_documents` and full-text ties beyond the fetch window follow index order.