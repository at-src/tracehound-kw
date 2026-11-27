# Build notes

## Where the build stands

- All tasks in `.kiro/specs/tracehound/tasks.md` and `.kiro/specs/more-adapters/tasks.md` are done.
- Suites: default 1120 passed, 1 skipped; `-m integration` 11 passed; property tests with `TRACEHOUND_FULL_TESTS=1` 207 passed (24.6 minutes).
- Adapters: `news`, `papers` (OpenAlex), `courts` (CourtListener, US, user token), `wiki` (English Wikipedia) and `files` (any data in the standard JSON Lines format).
- Reviews: `docs/reviews/part-7-8-9.md`, `docs/reviews/neutrality-examples.md`.

## Examples (`examples/`)

| Example | Adapter | Built from |
|---|---|---|
| `jensen-coverage` | files | The earlier Jensen collection, written as `documents.jsonl` and `sources.jsonl` by `scratch/examples/jensen_to_files.py`; every stage then ran in tracehound. |
| `transformer-papers` | papers | Live OpenAlex: "Attention Is All You Need", its most cited references and citing papers. |
| `loper-bright-rulings` | courts | Live CourtListener at the free-plan limits confirmed in the run settings. |
| `transformer-wiki` | wiki | Live Wikipedia: five articles on the Transformer, dated by page creation, with their reference links. |

A live news run on The Guardian (`runs/guardian-live`, 7 stories read in full) checked the news adapter end to end. It is not an example: Guardian text stays out of the repository, and its robots.txt states that use for AI or machine learning is not permitted, so no model step ran on it.

## Relate use

- One `.rl` file per run, opened read-only by every reading stage; snapshots per generation.
- Constraints and range indexes, full-text and vector indexes with `SEARCH`, `MERGE` and `UNWIND` batches in transactions, quantified path patterns bounded to 6 hops, `SHORTEST` paths, `CALL ()` subqueries, PageRank by iterative Cypher checked against networkx.
- The browser explorer runs Cypher in Relate's WASM build on the exported graph; the skill documents Relate's MCP server on stdio, read-only.
- Not done: compacting stores with `relate clone`. The Relate command-line tool is not installed and would be installed outside the workspace. The Jensen store is 28 MB; compaction would shrink it.

## Open points

- The completeness finding repeats its own figure in the partial-data clause, as Requirement 27.7 requires.
- Report figures name different populations (outlets carrying claims, ranked outlets, outlets in the run) with the same noun.
- The papers and courts examples have no claims: few abstract and syllabus sentences mention the subject.