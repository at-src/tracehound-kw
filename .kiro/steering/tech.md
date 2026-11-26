---
inclusion: always
---

# Tech

## Language and packaging

- **Python 3.11 or newer.**
- Packaged with `pyproject.toml` and published on PyPI as `tracehound`. Runnable without installation through `uvx tracehound …`.
- All functionality is a CLI subcommand. The CLI never prompts for input, uses clear exit codes, and supports `--json` output so agents and scripts can read results.
- Runtime dependencies stay few. Heavy extras (better embeddings, local models) are optional install extras, never defaults.

## Graph store: Relate

- **Relate** (`relate-db` on PyPI, imported as `relate`) is the graph database: embedded, one `.rl` file per run, queried with Cypher.
- The `.rl` file is the **single source of truth** for a run. Report JSON is exported from it.
- All database access goes through **one interface module**. The Relate implementation sits behind it, so another backend can be added without changing callers.
- Relate features in use: `MERGE`, quantified path patterns, `SHORTEST` paths, full-text indexes, vector indexes with `SEARCH`, and the WASM package for the browser explorer.
- Relate has no built-in graph algorithms. PageRank is computed with iterative Cypher updates and checked against networkx in tests.

## Collection and text

- Stories are discovered from each source's own news sitemaps, sitemaps, RSS feeds, topic pages, archive pages and, where `robots.txt` allows, site search pages. No search-engine scraping.
- One fetch option is opt-in and off by default: an archive fallback that reads, from the Internet Archive's public Wayback availability and CDX API, a source's listings and pages that its `robots.txt` allows but that could not be read directly for a reason other than an access control (for example HTTP 403, 404 or 410, a 5xx after back-off, or a timeout), with archived documents marked and counted separately. A URL that the source's `robots.txt` disallows is recorded as missing and is not looked up in the archive. `robots.txt` is always followed, paywalls, logins, CAPTCHAs and bot checks are never bypassed, and the user agent is never spoofed.
- Article text is extracted with `trafilatura`.
- Duplicates (wire copies, re-posts) are removed and relevance is filtered before any model sees the text.
- Citations are found without a model: hyperlinks, plus attribution phrases matched against a list of source names.

## Model use

- The model comes from the user's agent, or from a provider the user configures for direct CLI use. tracehound never ships keys.
- Tone is scored from headline and summary only, in batches, by three independent raters on a −2 to +2 scale. The median and rater agreement are published.
- Claims are found from sentences that mention the subject, never from whole articles.
- Every model step writes its exact inputs and outputs to the run folder.

## Tests

- **pytest** for unit tests, **Hypothesis** for property-based tests.
- `networkx` is a test dependency only.

## Report

- Static HTML, CSS and JavaScript generated from exported JSON. Opening a report needs no build step and works offline.
- The browser explorer runs live Cypher in Relate's WASM package. Relate's WASM build opens only in-memory and `opfs://` stores, so the explorer loads the run's exported graph JSON into an in-memory store. `tracehound serve` serves it locally over HTTP; the other report pages open straight from disk.
