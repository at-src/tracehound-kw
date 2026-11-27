# Build notes

State of the build, the decisions behind it, and what is left.

## Where the build stands

- Done: Parts 1 to 8 and Part 10. Part 9 is done except 9.5 (outlet profiles built with the source-builder agent) and the 9.9 checkpoint's neutrality check. The further adapters (`.kiro/specs/more-adapters/`) are done: courts, Wikipedia, and the blog, newsletter and press office kinds.
- Suites: `.venv/Scripts/python -m pytest -q` gives 1112 passed, 1 skipped. `-m integration` gives 9 passed.
- New commands: `update`, `diff`, `compare`, `skill`.
- New adapters: `papers` (OpenAlex), `courts` (CourtListener, US), `wiki` (English Wikipedia). Profiles: `sources/openalex.toml`, `sources/courtlistener.toml`, `sources/wikipedia_en.toml`.
- Review of this round: `docs/reviews/part-7-8-9.md`. Five High findings are fixed and one is open (Wikipedia dates).

## Examples (`examples/`)

Each folder holds the `.rl` graph, `run.toml`, `manifest.json` and the report. Reader pages are not copied.

- `jensen-coverage` (news): 1,641 stories from 40 outlets, 30 claims and three-rater tone scores.
  - It was built from the earlier Jensen collection in `.private/reference/jensen`, not by a new crawl. The script `scratch/examples/import_jensen.py` loads stories, sources, citations, claims and tone into the graph. tracehound itself then runs `rank`, `export` and `report`.
  - `manifest.json` records the loaded stages with the reason "loaded from an earlier collection of the same coverage". `language` is skipped because the data holds no sentence-level text.
  - The outlet profiles the run needed were generated into `scratch/jensen-sources/`, not `sources/`.
- `transformer-papers` (papers): "Attention Is All You Need" with its 12 most cited references and 14 citing papers in the same field, live from OpenAlex.
  - OpenAlex's reference list for this paper holds unrelated works, for example cancer and magnetometry papers. The new `same_field` setting, on by default, keeps only works in the seed's OpenAlex field.
  - The claims stage found no claims: only 5 abstract sentences mention "Transformer".
- `loper-bright-rulings` (courts): Loper Bright v. Raimondo with 10 cited rulings (Chevron, Skidmore, Marbury and others) and 10 citing rulings, live from CourtListener with your token.

## Decisions taken without you (please check)

1. **robots.txt and token APIs.** CourtListener's robots.txt disallows all unnamed agents and points to its REST API. Token-authenticated `api` requests now follow the API's terms instead of robots.txt. Every other request still follows robots.txt.
   - The token is sent only to the API host over HTTPS, is never cached or written, and is dropped on any redirect that changes scheme, host or port.
   - The change is in `collect/fetch.py`, at the `kind == "api" and authorization` check. Remove that check to restore strict robots.txt; the courts adapter then stops working.
2. **Papers references.** References are collected as documents in the corpus. The papers adapter fetches the most cited references in the same field, so the graph holds them with full metadata. References to works that were not collected are not written.
   - The design's Component 8.3 says references outside the corpus become `status = "reference"` documents. That part was not built.
   - New settings: `follow_references`, `max_references`, `max_citing`, `max_results`, `same_field`. arXiv seeds (`arxiv:<id>`) are looked up by their arXiv DOI.
3. **Examples.** There are three examples instead of two. `tests/unit/test_examples.py` requires at least one news and one papers example, where task 9.8 asked for exactly two.
4. **Skill registry.** `skill/agents.toml` lists `claude-code` (`.claude/skills/`) and the generic `.agents/skills/`. Other agents are one entry each in that file.
5. **Fixes to existing code.**
   - The CLI prints UTF-8 on any console code page. Before this, a non-Latin name crashed `--json` output on Windows.
   - The report's section list no longer shows two numbers.
   - The test case `blog` in `test_news.py` became `podcast network`, because `blog` is now a valid kind.

## Not done or not checked

- The neutrality-checker was not run on the three example reports.
- Task 9.5: no outlet profiles were built in `sources/` with the source-builder agent.
- Task 7.13: no separate local-server integration test for update, diff and compare. Unit tests drive them through the CLI end to end.
- Task 7.9: the adapter-isolation check over `update` and `diff` was not added.
- **Wikipedia dates are an open decision.** An article is dated by its last edit, so set the window to include recent edits.
- **Example reports.** The news report was opened in headless Edge: the page renders and the citation graph draws. The papers and courts reports were not opened. The "Read saved copy" links in the examples point to reader pages that are not copied.
- The 100-example property run (`TRACEHOUND_FULL_TESTS=1`) was not run.
- The user agent in `fetch.py` still links to `https://github.com/at-src/tracehound`. Change it if the repo moves.

## How the build is run

- `.kiro/steering/orchestration.md` describes briefs, batches and short reports. The spec-task sub-agent would not start in this session, so this round was built directly.
- Tests follow `.kiro/steering/testing.md`.