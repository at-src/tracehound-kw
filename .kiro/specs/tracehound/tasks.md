# Implementation Plan: tracehound

## Overview

The plan follows the nine build parts of the design in order. Each part depends only on the parts before it and ends with a checkpoint. The core (Part 1, Part 3 and the core tasks of Parts 2, 5 and 6) is built and tested against the fake adapter in `tests/fakes/adapter.py`; news code starts only after the collection core of Part 2 passes against the fake adapter, and papers code starts in Part 8.

All code is Python 3.11+. Every Python, pip and pytest command runs through the single project environment: `.venv/Scripts/python -m …` on Windows, `.venv/bin/python -m …` elsewhere.

Tests follow `.kiro/steering/testing.md`: each sub-task runs only the basic tests for its own code, and each top-level task ends with one test pass over the whole task, then the full suite, a round of fixes and the full suite again. Property tests are kept for Properties 2, 3, 9, 13, 16, 24, 41, 43, 47 and 54; each lives in `tests/properties/`, is named after its design property, runs 3 Hypothesis examples by default and 100 with `TRACEHOUND_FULL_TESTS=1`, sets `deadline=None` when it uses the store or threads, carries the comment `# tracehound-v1 Property N: <title>`, and states the requirements it validates in its docstring. Every other design property is covered by an ordinary or shared test. Unit tests mirror the package under `tests/unit/`. No test touches the network: fetching and models are faked, and integration tests use a local HTTP server on `127.0.0.1` and are marked `integration`.

## Tasks

- [x] 1. Part 1: Foundation
  - [x] 1.1 Set up the project, the environment and the package layout
    - Create the single virtual environment `.venv/` once; run every later Python, pip and pytest command through it (`.venv/Scripts/python -m …` on Windows)
    - Write `pyproject.toml`: name `tracehound`, `requires-python = ">=3.11"`, runtime dependencies `relate-db`, `trafilatura`, `lxml`, a `test` extra with `pytest`, `hypothesis`, `networkx`, an `embeddings` extra, the `tracehound` console script, the `tracehound.adapters` entry-point group, package data (`graph/queries/**/*.cypher`, `model/prompts/*.txt`, `analyse/lexicons/*.toml`, `adapters/lexicons/*.toml`, `report/findings.toml`, `report/site/**`, `skill/**`) and `project.urls` naming `https://github.com/at-src/tracehound-kw`; no `==` pins and no upper bounds
    - Install the dependencies with `python -m pip install -U <package>` through `.venv`, and the package itself in editable mode
    - Create the package layout from `structure.md` and the design: `src/tracehound/` with `cli.py`, `errors.py`, `config.py`, `graph/`, `graph/queries/`, `graph/queries/schema/`, `collect/`, `analyse/`, `analyse/lexicons/`, `model/`, `model/prompts/`, `adapters/`, `adapters/lexicons/`, `report/`, `report/site/`, `skill/`; `tests/unit/`, `tests/properties/`, `tests/fakes/`, `tests/fixtures/`; `docs/reviews/`
    - Configure pytest (test paths, the `integration` marker) and add `tests/conftest.py` that fails any test opening a socket to a host other than `127.0.0.1`
    - Check that `.gitignore` lists `.env`, `.private/`, `runs/` and `scratch/`
    - Keep `structure.md` in step with the real tree as files are created, adding the files listed in design open question Q13 (`model/`, `runs.py`, `update.py`, `errors.py`, `report/diff.py`, `adapters/lexicons/`, `tests/fakes/`, `compare.py`, `collect/wayback.py`, `collect/link_list.py`, `adapters/news_seeds.py`, `analyse/statements.py`, `analyse/review.py`, `report/findings.py`, `report/findings.toml`, `report/layout.py`) when each one is created
    - _Requirements: 1.14, 37.1, 37.4, 37.5, 37.6, 37.7_

  - [x] 1.2 Implement exit codes, the JSON envelope and the CLI skeleton
    - `errors.py`: `ExitCode` (OK 0, ERROR 1, USAGE 2, AWAITING_MODEL 3, PARTIAL 4, LOCKED 5, NOT_APPROVED 6), the exception types and one mapping from exceptions to exit codes
    - `cli.py`: `main(argv)` on `argparse` with global options `--json`, `--runs-dir`, `--quiet`, `--version`; the `Envelope` printed as exactly one JSON object under `--json`; logs and progress on stderr in every mode; no read from standard input
    - Register each subcommand in the task that implements it, so no subcommand exists without its behaviour
    - _Requirements: 1.2, 1.3, 1.4, 1.5, 1.6_

  - [x] 1.3 Write unit tests for the CLI skeleton
    - `--json` prints exactly one JSON object with the envelope fields; stderr carries logs; closed stdin never blocks; exceptions map to the documented exit codes
    - _Requirements: 1.2, 1.3, 1.4, 1.5, 1.6_

  - [x] 1.4 Implement the run configuration in `config.py`
    - Dataclasses `Subject`, `Window` (`contains`, `side`), `CollectSettings`, `SeedSettings`, `LinkListSettings`, `StatementSpec`, `ReportSettings`, `RelevanceSettings`, `PrimarySettings`, `CitedSourceName`, `ExcerptSettings`, `LanguageSettings`, `ModelSettings`, `HttpProviderSettings`, `RunConfig`; `Subject.patterns()` and `count_mentions`
    - `load_run_config` with `tomllib` and every validation rule of Component 1.2: window and event date, subject and aliases, unknown keys in every table, adapter name, cited-source keys, literal keys refused without echoing them, seeds, link-list path and format, `[[statements]]`, `archive_fallback` and archive limits, `[report]`, relevance and excerpt values; the first invalid value raises a usage error naming the field before any write
    - `write_run_config` from template text, no TOML writer dependency
    - _Requirements: 2.2, 2.3, 2.4, 2.5, 2.7, 2.8, 2.9, 2.10, 2.12, 2.13, 10.7, 13.8, 41.5, 43.6, 46.6_

  - [x] 1.5 Write property test for the run configuration round trip
    - **Property 1: Run configuration round trip**
    - Tag: `# tracehound-v1 Property 1: Run configuration round trip`
    - **Validates: Requirements 2.10, 2.11**

  - [x] 1.6 Write unit tests for configuration validation
    - Each rule fails with USAGE and names its field; a key-like value is refused and never echoed; seeds, link list and statements rules
    - _Requirements: 2.2, 2.3, 2.4, 2.5, 2.8, 2.9, 2.13, 41.5, 43.6, 46.6_

  - [x] 1.7 Implement the source profile loader and the `sources` subcommand
    - Load `sources/*.toml`; shared checks (required fields, credential-like key names refused, `min_interval_seconds` default); pass the adapter-specific part to the named adapter's `check_profile`; reject a profile whose `adapter` differs from `run.adapter`, naming the profile and both adapters
    - `tracehound sources` lists profiles; `--check [<key>]` validates one or all and exits USAGE on problems
    - _Requirements: 1.13, 2.6, 2.14, 14.2, 14.4, 14.5, 14.6, 14.7_

  - [x] 1.8 Implement the graph store interface in `graph/interface.py`
    - `GraphStore` protocol, `WriteStats`, `StoreLocked`, `StoreError`, `open_store`, `snapshot_store`
    - `load_query` from package resources, `list_queries`; header parsing (`returns:` or `does:`, `params:`, `mode:`); parameter-set check before running; write queries refused by `read`; unknown names raise `KeyError`
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.16, 3.17_

  - [x] 1.9 Check the Relate behaviour the design depends on
    - With scratch stores in `scratch/`, as the design's "Checking Relate behaviour" section describes: `EXPLAIN` of each query form, quantified path patterns and `SHORTEST`, `CALL` and `DELETE` forms, `percentileDisc` over nulls, vector and full-text index syntax, the files that make up a `.rl` store and how a snapshot must copy them, and whether a read-only open blocks a writer (open question Q4)
    - Record the results in `docs/reviews/relate-checks.md`; if a result contradicts the design, stop and report it before continuing
    - _Requirements: 3.13, 3.15_

  - [x] 1.10 Implement `RelateStore` in `graph/relate_store.py`
    - Open one `.rl` file per run with `relate.connect`; batches of at most 500 rows per transaction with rollback on failure; one retry on a retryable write conflict; cursors consumed into lists; locked store raised as `StoreLocked`; `relate_snapshot` following the checked storage behaviour
    - Relate is imported only in this module
    - _Requirements: 3.7, 3.8, 3.9, 3.11, 3.12, 3.13, 3.15, 1.17_

  - [x] 1.11 Write the schema and Part 1 query files
    - `queries/schema/01_…` to `09_…` (constraints, indexes, full-text and vector indexes) applied by `ensure_schema`
    - `upsert_run`, `run_info`, `runs_list`, `upsert_sources`, `upsert_documents`, `upsert_published`, `document_keys`, `document_by_url`, `graph_nodes`, `graph_relationships`; each with its header, parameters only, `ORDER BY` where many rows can return, bounded paths
    - _Requirements: 3.10, 3.14, 4.1, 4.2, 4.7, 4.11_

  - [x] 1.12 Write property test for idempotent loading
    - **Property 2: Idempotent loading**
    - Tag: `# tracehound-v1 Property 2: Idempotent loading`; uses the store, `deadline=None`
    - **Validates: Requirements 3.7**

  - [x] 1.13 Write property test for save, snapshot and reopen
    - **Property 3: Save, snapshot and reopen**
    - Tag: `# tracehound-v1 Property 3: Save, snapshot and reopen`; uses the store, `deadline=None`
    - **Validates: Requirements 3.13, 32.1**

  - [x] 1.14 Write property test for query headers and bodies
    - **Property 4: Query headers match bodies**
    - Tag: `# tracehound-v1 Property 4: Query headers match bodies`; also scans every Python module for Cypher text
    - **Validates: Requirements 3.3, 3.5**

  - [x] 1.15 Write unit tests for the store
    - Unknown query name; parameter mismatch; write query on `read`; batch rollback; locked store maps to LOCKED; `snapshot_store` gives a store that reopens; schema is safe to apply twice
    - _Requirements: 3.4, 3.9, 3.10, 3.11, 3.16, 3.17_

  - [x] 1.16 Implement the adapter interface, the registry and the `adapters` subcommand
    - `adapters/base.py`: `DocumentType`, `Nouns`, `CitationContext`, `CitedDocument`, `Unreadable`, `SourceAdapter` protocol, `get_adapter`, `check_adapter`; registry filled only from the `tracehound.adapters` entry-point group; adapters failing a check are left out with the reason
    - `tracehound adapters` lists every registered adapter with its domain, document types, citation kinds and analyses
    - Document the adapter interface for adapter authors in `CONTRIBUTING.md` and in the module docstrings
    - _Requirements: 1.12, 5.1, 5.2, 5.3, 5.4, 5.5, 5.7, 5.9, 5.10_

  - [x] 1.17 Implement the analysis registry and stage gating
    - `analyse/registry.py`: `AnalysisSpec`, `ANALYSES`, `applies`
    - A shared stage runner used by every stage subcommand: checks `applies`, records `skipped` with the reason in `manifest.json` and on the latest `Run` node, prints `"skipped": true` and exits OK; adds finished analyses to `analyses_ran` (for the read-only stages `export` and `report`, skip records and finished analyses go to `manifest.json` only and the graph is not written); leaves `analyses_ran` unchanged on any other exit code; refuses a stage whose prerequisite stage has not finished with USAGE
    - _Requirements: 1.7, 1.15, 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7_

  - [x] 1.18 Implement the fake adapter for tests
    - `tests/fakes/adapter.py`: domain `fake`, its own document types (including `primary`), one citation kind, its own analyses list, documents from in-memory synthetic records; registered for tests only
    - _Requirements: 5.6, 5.8_

  - [x] 1.19 Implement the run folder, `init`, `status` and `query`
    - `tracehound init <run>`: create `runs/<run>/`, write `run.toml` (from arguments or `--from-config`), create the graph and its schema, write the generation 1 `Run` node and `manifest.json`; on a rejected configuration write nothing
    - `tracehound status <run>`: generation, stage status, counts, pending model requests, analyses that apply
    - `tracehound query <run> <name>`: run one named read query with `--param` and `--limit`; unknown name exits USAGE
    - _Requirements: 1.9, 1.11, 1.16, 2.1, 2.15, 3.15, 4.7_

  - [x] 1.20 Write property test for profiles checked by their own adapter
    - **Property 34: Profiles are checked by their own adapter**
    - Tag: `# tracehound-v1 Property 34: Profiles are checked by their own adapter`
    - **Validates: Requirements 2.6, 14.5**

  - [x] 1.21 Write unit tests for adapters, the analysis registry and the run commands
    - Registration checks and rejection reasons; `applies` for each analysis and the fake adapter; skipped stage output and manifest record; stage out of order; `init` writes nothing on invalid input; `status` and `query` output under `--json`
    - _Requirements: 1.7, 1.9, 1.11, 1.15, 2.15, 5.4, 5.5, 6.2, 6.3, 6.6_

  - [x] 1.22 Checkpoint: Part 1
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 1, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-1.md`
    - Ensure all tests pass, ask the user if questions arise.

- [x] 2. Part 2: Collection core and news adapter
  - [x] 2.1 Implement the polite fetcher in `collect/fetch.py`
    - `FetchResult` and its outcomes; the fixed user agent `tracehound/<version> (+https://github.com/at-src/tracehound-kw)` on every request, never changed; `robots.txt` read before the first request to a host and followed for every URL, disallowed URLs recorded with outcome `robots` and never requested; per-host interval with an injectable clock and `Crawl-delay`; back-off on 429 (with `Retry-After`) and 503 up to `max_retries`; budget answers stop the host; size caps per kind with `too_large`; redirect cap; timeout; only `http` and `https`
    - Paywall, login and bot-check markers from the profile: the page is requested once, recorded as missing with its reason, and never retried with other headers, cookies or user agents
    - Cache in the run folder keyed by SHA-256 (listings keyed per generation); offline mode serves only the cache; hardened parsing limits
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9, 7.10, 7.12, 7.13, 7.14, 37.2, 48.1, 48.6_

  - [x] 2.2 Write tests for polite fetching
    - Covers design Property 7 (Polite fetching) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - fake clock and fake transport
    - **Validates: Requirements 7.2, 7.3, 7.4, 7.5, 7.12**

  - [x] 2.3 Write tests for size caps
    - Covers design Property 8 (Size caps) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 7.6**

  - [x] 2.4 Write unit tests for the fetcher
    - Fake transport: robots, Crawl-delay, 429 with `Retry-After`, 503 back-off, budget answer, size cap, redirect cap, timeout, non-HTTP schemes, paywall and bot-check markers, offline cache, listings keyed per generation, constant user agent
    - _Requirements: 7.1, 7.7, 7.8, 7.9, 7.10, 7.13, 7.14_

  - [x] 2.5 Implement URL canonicalisation and copy collapse in `collect/dedup.py`
    - `canonicalise_url(url, profile)`; rules in order: canonical URL or external id, adapter rules, near-duplicate text by MinHash word 5-gram Jaccard at or above 0.9; `copies` count on kept documents, no chains, no node for a copy; `collect/signatures.jsonl` and `collect/copies.jsonl`; comparison against stored signatures for later generations
    - _Requirements: 9.1, 9.2, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.10_

  - [x] 2.6 Write tests for URL canonicalisation
    - Covers design Property 5 (URL canonicalisation) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 9.1**

  - [x] 2.7 Write property test for copy collapse
    - **Property 9: Copy collapse is idempotent and order-independent**
    - Tag: `# tracehound-v1 Property 9: Copy collapse is idempotent and order-independent`
    - **Validates: Requirements 9.5, 9.7**

  - [x] 2.8 Implement the relevance filter in `collect/relevance.py`
    - Word-bounded, case-insensitive mention counts with headline counted double by default; `min_mentions` and `keywords_any`; exemptions for `found_by` values `seed`, `citation`, `link_list` and `upstream`; outcomes recorded per candidate; non-relevant documents counted on their profile and not written to the graph
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.6, 10.8_

  - [x] 2.9 Write unit tests for copy collapse and relevance
    - Each copy-collapse rule; copies against stored signatures; relevance thresholds, keywords and exemptions
    - _Requirements: 9.2, 9.4, 9.8, 9.9, 10.1, 10.2, 10.3, 10.6_

  - [x] 2.10 Implement the completeness record in `collect/completeness.py`
    - One record per profile with the funnel counts, `Completeness.check()` identities, counts for the current generation only on update, written through the store with `set_completeness.cypher`
    - _Requirements: 8.5, 11.1, 11.2, 11.3, 11.4, 11.6_

  - [x] 2.11 Implement primary documents and excerpt limits
    - `collect/primary.py`: primary documents from `[primary] urls` and `domains`, requested during collect, `counted = false`, sources for primary hosts, matching against `cited_sources` domains
    - `collect/excerpts.py`: `clip_excerpts` with at most `max_per_document` excerpts of at most `max_words` words, one ellipsis when clipped, headline stored as extracted
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.6, 12.7, 12.8, 13.1, 13.2, 13.5, 13.6, 13.7_

  - [x] 2.12 Implement the collection driver and the `collect` subcommand
    - `collect/run.py`: per profile, discovery and reading through the run's adapter only; up to `max_hosts_in_parallel` hosts at once with store calls on the main thread; document ids `d-<sha256[:16]>`; `counted`, `status` and `found_by`; unreadable candidates written with their reason; copy collapse, relevance, primary documents, completeness; `collect/candidates.jsonl`, `extracted.jsonl`, `discovery.json`; loading through the upsert queries; known documents skipped; idempotent reruns; PARTIAL when a budget or cap was reached
    - `tracehound collect <run>` with `--offline`, `--source`, `--max-pages`
    - Tested against the fake adapter only
    - _Requirements: 4.5, 4.6, 4.15, 7.11, 8.1, 8.2, 8.4, 8.6, 8.8, 8.9, 8.10, 11.3_

  - [x] 2.13 Write tests for excerpt limits in the graph
    - Covers design Property 36 (Excerpt limits) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - this task covers the graph; task 6.4 extends it to `report.json` and `graph.json`
    - **Validates: Requirements 13.1, 13.4, 13.7, 27.5, 38.2**

  - [x] 2.14 Write unit tests for the collection driver with the fake adapter
    - Unreadable candidates, counted flag, document ids, reruns leave the graph unchanged, primary documents, excerpt clipping, completeness identities, PARTIAL exit
    - _Requirements: 4.5, 4.6, 8.4, 8.9, 11.2, 11.6, 12.7, 13.6, 13.7_

  - [x] 2.15 Implement recall against a link list in `collect/link_list.py`
    - Parse text and CSV link lists; canonicalise entries; `invalid` and `out_of_scope` entries recorded and left out of recall; `found`, `seen_not_kept`, `not_found` per profile and overall; `--link-list` and `--add-missing` (missing links read as seeds with `found_by = "link_list"`); `collect/link_list.jsonl`; `link_list_recall.cypher`
    - _Requirements: 43.1, 43.2, 43.3, 43.4, 43.5, 43.6_

  - [x] 2.16 Write tests for link-list recall
    - Covers design Property 46 (Link-list recall) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 43.1, 43.2, 43.3, 43.4**

  - [x] 2.17 Implement the news profile check and the news adapter shell
    - `adapters/news.py`: domain `news`, document types (story, video, podcast, liveblog, primary), analyses, citation kinds, nouns ("story"/"stories", "outlet"/"outlets"), `check_profile` (domains, listing methods, `site_search` templates on the profile's own domains, access markers, rate settings), `check_settings`, `source_for`, `dedup_rules` (video, podcast and liveblog rule); registered under the `tracehound.adapters` entry-point group
    - A small synthetic news profile under `tests/fixtures/`
    - _Requirements: 9.3, 14.3, 14.5, 5.3_

  - [x] 2.18 Implement the listing readers in `collect/listings.py`
    - News sitemap, sitemap index with child sitemaps up to `max_sitemap_depth`, RSS and Atom, HTML topic and archive pages, archive templates with `{yyyy}`, `{mm}`, `{dd}`, site search result pages; XML parsed with `lxml` with entity resolution and network access off; malformed or oversized listings recorded as unreadable
    - _Requirements: 8.3, 15.2, 15.3, 15.4, 15.11, 37.2_

  - [x] 2.19 Implement news discovery (Algorithm A2)
    - `NewsAdapter.discover`: methods in the profile's order; window filter in the window's timezone with undated entries kept; listing prefilter; unique canonical URLs on the profile's domains; known documents skipped and counted; `max_pages_per_source`, `max_listing_pages_per_source` and `max_search_pages_per_source`; site search only on the profile's own domains and only where `robots.txt` allows; methods and results in `discovery.json`
    - _Requirements: 8.7, 8.8, 10.5, 15.1, 15.5, 15.6, 15.7, 15.8, 15.9, 15.10, 15.11, 48.7_

  - [x] 2.20 Write tests for discovery and the window
    - Covers design Property 6 (Discovery respects the window and counts every entry) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 8.6, 15.5, 15.6, 15.7, 15.9, 32.4**

  - [x] 2.21 Write tests for site search
    - Covers design Property 44 (Site search stays on the source's own site) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 48.7**

  - [x] 2.22 Implement HTML extraction and news reading
    - `collect/extract_html.py`: `trafilatura` extraction with scripts and styles discarded first; date and headline fallbacks with their flags; partial text below `min_full_text_chars`; extraction errors recorded as unreadable
    - `NewsAdapter.read`: document type, bylines as printed, metadata, summary and sentences
    - _Requirements: 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.8, 37.3_

  - [x] 2.23 Write unit tests for listings, discovery and extraction
    - Each listing reader on small synthetic sitemaps, feeds, listing and site search pages; malformed and oversized listings; discovery caps; extraction on synthetic fixtures with date and headline fallbacks
    - _Requirements: 8.3, 15.2, 15.3, 15.4, 15.6, 16.2, 16.3, 16.5, 16.8_

  - [x] 2.24 Implement news seed URLs and the upstream walk (Algorithm A15)
    - `adapters/news_seeds.py`: seeds from `[seeds] urls` and `--seed`, canonicalised and merged; every readable seed kept as `found_by = "seed"`; body links followed up to `follow_depth` hops, `max_links_per_document` per page and `max_upstream_pages` in total; no URL read twice; order-independent; seeds outside the included sources under a run-local `site_<host>` source (design Q18); upstream pages outside the profiles stored as reference or primary documents; `collect/seeds.json`; robots-disallowed seeds and pages recorded with outcome `robots`
    - _Requirements: 46.1, 46.2, 46.3, 46.4, 46.5, 10.6_

  - [x] 2.25 Write tests for seeds and the upstream walk
    - Covers design Property 45 (Seeds are kept and the upstream walk is bounded) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 46.1, 46.2, 46.3, 46.4**

  - [x] 2.26 Implement the opt-in archive fallback (Algorithm A14)
    - `collect/wayback.py`: off by default; turned on only by `archive_fallback = true` in `run.toml` or `--archive-fallback` on `init`, `collect`, `run` or `update`, which writes the setting to `run.toml` and records it per generation in `manifest.json`
    - `fallback_applies`: only for listings and pages that the source's `robots.txt` allows and whose direct read gave `http_error` 404, 410 or 5xx after back-off (a 403 is an access control and never eligible), or `timeout`; never for outcomes in `ARCHIVE_INELIGIBLE_OUTCOMES` (including `robots`, `paywall`, `login`, `bot_check`); a robots-disallowed URL is never named in any CDX, availability or capture request
    - Availability and CDX requests and capture reads through the shared fetcher with the same user agent, the Internet Archive's own `robots.txt`, `archive_min_interval_seconds` and `max_archive_requests_per_source`; a CAPTCHA or login answer stops the fallback for the profile; documents marked `access = "archived"` and counted in `read_archived`
    - _Requirements: 7.15, 48.2, 48.3, 48.4, 48.5, 48.8, 48.9_

  - [x] 2.27 Write tests for the archive fallback
    - Covers design Property 42 (Archive fallback is off by default and marks what it reads) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 48.3, 48.4, 48.5**

  - [x] 2.28 Write property test for robots.txt
    - **Property 41: robots.txt is followed**
    - Tag: `# tracehound-v1 Property 41: robots.txt is followed`; random `robots.txt` rules and fetch settings, archive fallback on and off, covering listings, site search pages, seeds, upstream pages and every Wayback request
    - **Validates: Requirements 48.1, 48.2**

  - [x] 2.29 Write property test for the access line
    - **Property 43: The access line holds in every mode**
    - Tag: `# tracehound-v1 Property 43: The access line holds in every mode`
    - **Validates: Requirements 48.5, 48.6**

  - [x] 2.30 Write tests for the completeness funnel
    - Covers design Property 10 (Completeness funnel) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - synthetic sources with seeds and with the archive fallback on; task 7.4 extends it to runs extended by `update`
    - **Validates: Requirements 11.2, 11.4, 11.8**

  - [x] 2.31 Write unit tests for seeds and the Wayback client
    - Seed reading and the upstream walk on synthetic link structures; Wayback client against synthetic CDX and availability answers (captures, no capture, cap reached, CAPTCHA answer); `--archive-fallback` written to `run.toml` and `manifest.json`
    - _Requirements: 46.2, 46.5, 48.8, 48.9_

  - [x] 2.32 Write the news collection integration test
    - Local `http.server` on `127.0.0.1` with synthetic sites: robots files, news sitemaps, sitemap indexes, feeds, topic, archive and site search pages, article and primary pages, blocked, paywalled, oversized and malformed cases; a synthetic Wayback-shaped server on another local port; runs with the archive fallback off and on, with seeds and with a link list; marked `integration`
    - _Requirements: 8.1, 8.2, 11.2, 43.1, 46.1, 48.1, 48.3, 48.4_

  - [x] 2.33 Checkpoint: Part 2
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 2, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-2.md`
    - Ensure all tests pass, ask the user if questions arise.

- [x] 3. Part 3: Citations and graph analysis
  - [x] 3.1 Implement the citation core and the `cite` subcommand
    - `analyse/citations.py` (Algorithm A4): link resolution in order (known document, copy URL, primary domain, profile domain, cited source, other host); the source-name matcher built from profiles and `cited_sources`; cited-but-not-collected sources (`site_<host>` with `in_corpus = false`); no self-citations; one edge per (from, to, kind) with counts; evidence stored within excerpt limits; `delete_cites_from` before re-detection; `later` flag
    - Query files `delete_cites_from`, `upsert_cites_document`, `upsert_cites_source`
    - `tracehound cite <run>`; tested with the fake adapter's citation kind
    - _Requirements: 4.8, 9.11, 13.3, 17.1, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7, 17.9, 17.10_

  - [x] 3.2 Implement the news citation rules
    - `NewsAdapter.find_citations`: hyperlinks and credits from attribution phrases (`adapters/lexicons/*.toml`) matched against source names; `kind` values `link`, `credit`, `first_credit`; `cited_documents` for primary documents
    - _Requirements: 4.3, 17.8_

  - [x] 3.3 Write tests for self-citations and edge kinds
    - Covers design Property 11 (No self-citations and one edge per kind) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 4.8, 17.4, 17.5**

  - [x] 3.4 Write tests for attribution matching
    - Covers design Property 12 (Attribution matching) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 17.8**

  - [x] 3.5 Write tests for idempotent citation detection
    - Covers design Property 39 (Citation detection is idempotent) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 17.7, 17.10**

  - [x] 3.6 Write unit tests for citations
    - Link resolution order; credit detection on synthetic sentences; self-citation rules; `later` flag; cited-source nodes
    - _Requirements: 17.2, 17.3, 17.4, 17.6, 17.8, 17.9_

  - [x] 3.7 Implement the traversal queries and the `trace` subcommand
    - Query files `upstream`, `downstream`, `reach`, `reach_of`, `claim_reach`, `shortest_path`, `origin`, bounded to 6 hops, primary documents handled as end points, copies counted once
    - `tracehound trace <run>` with `--id` or `--url` (including a seed's URL as given) and `--direction`; unknown id or URL exits USAGE
    - _Requirements: 1.10, 1.16, 12.5, 18.1, 18.2, 18.3, 18.4, 18.5, 18.6, 18.7, 18.8, 18.9, 18.10, 18.11, 46.7_

  - [x] 3.8 Write tests for reach
    - Covers design Property 14 (Reach counts distinct documents) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 9.6, 9.11, 18.3, 18.4, 18.5**

  - [x] 3.9 Write tests for upstream and downstream depths
    - Covers design Property 15 (Upstream and downstream depths) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - networkx as reference; uses the store, `deadline=None`
    - **Validates: Requirements 18.1, 18.2, 18.11**

  - [x] 3.10 Write unit tests for the traversal queries
    - Each query on small hand-built graphs with known answers; unknown ids; `trace` output under `--json`
    - _Requirements: 18.6, 18.7, 18.8, 18.9, 18.10, 1.10_

  - [x] 3.11 Implement the PageRank driver and the `rank` subcommand
    - `analyse/rank.py` (Algorithms A8 and A21): iterative Cypher through the `pagerank_*` query files; weights as summed `CITES.count` per pair (design Q14) and unit weights for the unweighted variant; main, `d50`, `d95` and `unweighted` variants; tolerance and iteration cap with non-convergence recorded; empty set handled; `source_ranking` and `pagerank_scores`; `spearman` with ties and rank agreement on the latest `Run` node
    - `tracehound rank <run>` with `--iterations` and `--tolerance` validated
    - _Requirements: 4.14, 19.1, 19.2, 19.3, 19.4, 19.5, 19.6, 19.7, 19.8, 19.9, 45.1, 45.2, 45.3, 45.4, 45.6_

  - [x] 3.12 Write property test for PageRank against networkx
    - **Property 13: PageRank matches networkx**
    - Install `numpy` and `scipy` with `python -m pip install -U numpy scipy` through `.venv`, and add both to the `test` extra in `pyproject.toml` without pins; the networkx reference `networkx.pagerank` needs them
    - Tag: `# tracehound-v1 Property 13: PageRank matches networkx`; uses the store, `deadline=None`
    - **Validates: Requirements 19.1, 19.3**

  - [x] 3.13 Write property test for PageRank sensitivity and rank agreement
    - **Property 47: PageRank sensitivity variants and rank agreement**
    - Tag: `# tracehound-v1 Property 47: PageRank sensitivity variants and rank agreement`; uses the store, `deadline=None`
    - **Validates: Requirements 45.1, 45.2, 45.3**

  - [x] 3.14 Write unit tests for PageRank
    - Each variant on hand-built graphs; non-convergence; empty graph; invalid options; reruns give the same values; `spearman` with ties
    - _Requirements: 19.5, 19.7, 19.8, 19.9, 45.4, 45.6_

  - [x] 3.15 Checkpoint: Part 3
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 3, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-3.md`
    - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Part 4: Model steps and credit resolution
  - [x] 4.1 Implement the model providers
    - `model/provider.py`: `ModelProvider` with `FakeProvider`, the agent handoff provider (requests written to `model/<stage>/<request-id>/`, AWAITING_MODEL while any `response.txt` is missing, nothing written to the graph while pending) and the HTTP provider (OpenAI-compatible chat completions over `urllib`, key read at call time from the variable named in `api_key_env`, never written or logged)
    - Paid-call rules: the HTTP provider is paid unless `paid = false` on a loopback host; a paid stage without `--approve-model-calls` exits NOT_APPROVED; `--plan` prints the request counts with any provider and makes no call
    - _Requirements: 20.1, 20.2, 20.3, 20.4, 20.5, 20.6, 20.7, 20.8, 20.9, 20.10, 20.11, 20.12_

  - [x] 4.2 Implement the call log, the prompts and delimiting
    - `model/log.py`: exact inputs and outputs of every attempt under the run folder
    - `model/prompts/*.txt` system prompts with the data warning; `model/delimit.py` with markers removed from the data and present exactly once at start and end
    - _Requirements: 21.1, 21.2, 21.3, 21.4, 21.5, 21.6, 21.9_

  - [x] 4.3 Write property test for delimiting
    - **Property 16: Delimiting cannot be escaped**
    - Tag: `# tracehound-v1 Property 16: Delimiting cannot be escaped`
    - **Validates: Requirements 21.3**

  - [x] 4.4 Write unit tests for providers, the call log and prompts
    - Prompt files contain the data warning; agent handoff files; paid-call plan and refusal; missing key; local HTTP provider without a key against a local test server; key never written to the run folder or logs
    - _Requirements: 20.2, 20.5, 20.6, 20.8, 20.9, 20.11, 21.1, 21.4_

  - [x] 4.5 Implement the tone stage and the `tone` subcommand
    - `analyse/tone.py` (Algorithms A6 and A7): counted documents sorted by id in batches of `tone_batch_size`; headline and summary only; three independent rater requests per batch; `validate_tone_response`; one retry on an invalid response; failed batches recorded and PARTIAL; median, rater count, spread and agreement written with `set_tone`; only unrated documents on update; no request when nothing is to be rated
    - `tracehound tone <run>` with `--plan` and `--approve-model-calls`, gated to news and posts
    - _Requirements: 21.7, 21.8, 22.1, 22.2, 22.3, 22.4, 22.5, 22.6, 22.8, 22.10, 22.11_

  - [x] 4.6 Write tests for tone response validation
    - Covers design Property 17 (Tone response validation) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 21.7, 22.4**

  - [x] 4.7 Write tests for tone aggregation
    - Covers design Property 18 (Tone aggregation bounds) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 22.6**

  - [x] 4.8 Write tests for agent handoff
    - Covers design Property 20 (Agent handoff equivalence) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - scripted fake agent; uses the store, `deadline=None`
    - **Validates: Requirements 20.2, 20.3**

  - [x] 4.9 Implement claim finding and the `claims` subcommand
    - `analyse/embed.py`: default standard-library embedder (256 dimensions, design Q9)
    - `analyse/claims.py` (Algorithm A5): subject sentences of counted documents only; deterministic local grouping with leaders and threshold; extension of saved groups on update; label requests of at most `samples_per_group` sentences per group and `claim_groups_per_call` groups per call; strict response schema with one retry; claim keys derived from the normalised label; one `CARRIES` per document and claim
    - `tracehound claims <run>` with `--plan` and `--approve-model-calls`
    - _Requirements: 23.1, 23.2, 23.3, 23.4, 23.5, 23.6, 23.8, 23.9, 23.10_

  - [x] 4.10 Write tests for sentence grouping
    - Covers design Property 19 (Sentence grouping and extension) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 23.2, 23.6**

  - [x] 4.11 Write tests for allowed model input fields
    - Covers design Property 21 (Model inputs carry only allowed fields) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 21.6, 22.1, 23.1**

  - [x] 4.12 Write unit tests for tone and claims
    - Tone request contents; validation and retry; failed batches; group extension; label acceptance and rejection
    - _Requirements: 22.2, 22.5, 22.10, 22.11, 23.3, 23.4, 23.9_

  - [x] 4.13 Implement credit resolution and the `resolve` subcommand
    - `analyse/resolve.py` (Algorithm A12) with `credit_candidates`, `resolve_credits` and `trim_source_credits`: each credit sentence resolved to the earliest counted document of the credited source carrying the same claim at or before the citing document; `resolution = "claim_date"`; unresolved sentences kept on Document → Source credits; other `CITES` kinds unchanged; no model use
    - `tracehound resolve <run>`; no-op when there are no credits
    - _Requirements: 4.10, 24.1, 24.2, 24.3, 24.4, 24.5, 24.7, 24.8, 24.9_

  - [x] 4.14 Write tests for credit resolution
    - Covers design Property 32 (Credit resolution) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 24.1, 24.2, 24.4, 24.5**

  - [x] 4.15 Write unit tests for credit resolution
    - Hand-built graphs: resolved, unresolved, partly resolved, same-day ordering, no credits
    - _Requirements: 24.2, 24.3, 24.4, 24.8, 24.9_

  - [x] 4.16 Checkpoint: Part 4
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 4, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-4.md`
    - Ensure all tests pass, ask the user if questions arise.

- [x] 5. Part 5: Coverage analysis
  - [x] 5.1 Implement the language rules and the `language` subcommand
    - `analyse/language.py` and `analyse/lexicons/*.toml`: `classify_framing` (asserted, hedged, denied, label) with the stated precedence; loaded words; unnamed sources; `set_framing` and `set_language`; idempotent reruns
    - `tracehound language <run>`, gated to news and posts
    - _Requirements: 4.4, 4.9, 25.1, 25.2, 25.3, 25.4, 25.9_

  - [x] 5.2 Write tests for framing classification
    - Covers design Property 22 (Framing classification) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 25.1**

  - [x] 5.3 Implement language-rule review samples
    - `analyse/review.py` (Algorithm A20): `--sample <n>` with half of each family's sample drawn from misses; `--holdout` sample sharing no item with the main sample; `--review <csv>` scoring; rows with empty marks left out; precision and recall stored separately for main and held-out samples on the latest `Run` node; mismatched review files refused
    - _Requirements: 25.5, 25.7, 25.8, 25.10, 44.1, 44.2, 44.3, 44.4, 44.5, 44.6, 44.7_

  - [x] 5.4 Write tests for the language-rule recall estimate
    - Covers design Property 48 (Language-rule recall estimate) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 44.1, 44.2, 44.3, 44.4**

  - [x] 5.5 Write unit tests for language rules and review
    - Framing precedence including `label` patterns; loaded-word and unnamed-source counts; samples with hits and misses; held-out sample; scoring; invalid `--sample` and review files
    - _Requirements: 25.1, 25.3, 25.4, 25.5, 25.7, 25.8, 44.5, 44.7_

  - [x] 5.6 Implement the coverage queries and statistics
    - `analyse/stats.py` and query files `first_reporter`, `claim_framing`, `tone_by_source`, `tone_agreement`, `loaded_words`, `unnamed_sources`, `timeline_daily`, `source_table`
    - _Requirements: 26.2, 26.3, 26.4_

  - [x] 5.7 Write tests for first reporter
    - Covers design Property 23 (First reporter) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 26.2**

  - [x] 5.8 Implement the before-and-after comparison
    - `queries/event_split.cypher` and its use in `analyse/stats.py`: before, on-or-after and undated counts per source for documents, citations, tone and framing
    - _Requirements: 26.5, 26.6, 26.8_

  - [x] 5.9 Write tests for the event split
    - Covers design Property 35 (Event split covers every document once) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 26.5, 26.8**

  - [x] 5.10 Implement the region breakdowns
    - Query files `timeline_region` and `region_compare`, with sources that have no region grouped as `unknown`
    - _Requirements: 42.1, 42.2, 42.4_

  - [x] 5.11 Write tests for region breakdowns
    - Covers design Property 49 (Region breakdowns add up) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - this task covers the query sums and bases; task 6.4 adds the "By region" section clauses; uses the store, `deadline=None`
    - **Validates: Requirements 42.1, 42.2, 42.3**

  - [x] 5.12 Implement later statements carried
    - `analyse/statements.py` (Algorithm A18), called by the `resolve` stage: `Statement` nodes from `[[statements]]`; `MENTIONS` by link to the primary document or by phrase in the headline or a sentence, only for documents dated on or after the statement date, with `via` and sentence indexes; no model use; nothing written when no statements are named
    - Query files `upsert_statements`, `upsert_mentions`, `document_targets`, `later_statements`, `later_statements_by_source`
    - _Requirements: 4.12, 4.13, 41.1, 41.2, 41.3, 41.6_

  - [x] 5.13 Write tests for later statements
    - Covers design Property 50 (Later statements carried) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - this task covers the counts and mentions; task 6.4 adds the section text clauses; uses the store, `deadline=None`
    - **Validates: Requirements 41.1, 41.2, 41.3, 41.4**

  - [x] 5.14 Write unit tests for the coverage queries
    - Event split, region queries, later-statement mentions, timeline and source table on hand-built graphs
    - _Requirements: 26.3, 26.4, 26.6, 41.2, 41.6, 42.4_

  - [x] 5.15 Checkpoint: Part 5
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 5, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-5.md`
    - Ensure all tests pass, ask the user if questions arise.

- [x] 10. Full local text, reader pages and Relate-native search
  - [x] 10.1 Implement Text and Sentence storage and indexes
    - Schema files `schema/08_sentence_embedding.cypher` (vector index on `Sentence.embedding`, 256 dimensions, cosine, replacing the unused `Document.embedding` index), `10_text_doc.cypher`, `11_sentence_key.cypher`, `12_text_fulltext.cypher`, `13_sentence_fulltext.cypher`; `ensure_schema` stays idempotent
    - Query files `upsert_texts`, `upsert_sentences` (`vector(…, 256, FLOAT32)`), `set_sentence_groups`; remove `embedding` from `upsert_documents` and the `Document` rows
    - Collect writes `(Document)-[:HAS_TEXT]->(Text {doc_id, text})` for every document read in full or in part, text identical to `collect/extracted.jsonl`; claims writes `(Document)-[:HAS_SENTENCE]->(Sentence {key, doc_id, index, text, published_at, embedding})` for every subject sentence with `HashedEmbedder`
    - `graph_nodes` and `graph_relationships` leave out `Text`, `Sentence`, `HAS_TEXT` and `HAS_SENTENCE`
    - Tests: design Property 57 (Export leaves out Text and Sentence nodes) as an ordinary test with fixtures, not a property test; reruns leave the graph unchanged; one `Text` per document read in full or in part and none for others
    - _Requirements: 3.10, 13.1, 13.4, 27.5, 27.9, 49.1, 49.2_

  - [x] 10.2 Implement claim grouping through Relate's vector index, with the equivalence property test and the Relate index check
    - `group_sentences_indexed` and `extend_groups_indexed` in `analyse/claims.py` (Algorithm A5, production path): leaders from `leader_candidates.cypher` (`SEARCH` over `Sentence {leader: true}`), candidates kept down to threshold − 0.05, threshold 0.6 and ties on exact cosine of the stored FLOAT32 values, earliest-created leader on ties, sentences in publication time, document id, index order; `sentence_count.cypher` for `k`; exact fallback over `leader_embeddings.cypher`; `group_id` and `leader` written onto every `Sentence`
    - The `claims` stage and `update` use the indexed path; `group_sentences` stays as the reference used only in tests
    - Relate check: with a scratch store in `scratch/`, test whether vector `SEARCH` is exact or approximate on the installed Relate and how the `leader` filter combines with it, set `K_ALL` from the result, and record it in `docs/reviews/relate-checks.md` (design Q23)
    - Property test for **Property 55: Vector-index grouping equals reference grouping**, tag `# tracehound-v1 Property 55: Vector-index grouping equals reference grouping`; the reference runs on the stored FLOAT32 values read back from the graph; generated sets include more leaders than `k` and equal similarities to two leaders; uses the store, `deadline=None`
    - _Requirements: 23.2, 23.6, 49.3, 49.4, 49.5, 49.6_

  - [x] 10.3 Implement the `search` subcommand
    - `analyse/search.py` (Component 4.7) and query files `search_texts` and `search_sentences`; `tracehound search <run> "<text>" [--kind documents|sentences|both] [--limit N] [--json]`
    - Full-text over `Document` headline and summary and `Text.text`; vector `SEARCH` over `Sentence.embedding` with the query embedded by `HashedEmbedder`; each hit with document id, headline, url, source, date, score, the matched sentence and its claim key when it carries one; order score descending, then document id, then sentence key; read-only open; LOCKED when a writer holds the graph; USAGE on empty or whitespace-only text
    - Rewrite `similar_documents.cypher` over `Sentence.embedding`
    - Tests: design Property 56 (Search is deterministic and read-only) as an ordinary test with fixtures, not a property test; same hits in the same order on two calls; SHA-256 of the `.rl` file unchanged; LOCKED and USAGE cases; `--json` output
    - _Requirements: 49.7, 49.8, 49.9, 49.10, 49.11, 1.1_

  - [x] 10.4 Remove the excerpt cap in collect and the clipping code paths
    - Remove `ExcerptSettings`, the `[excerpts]` table and `clip_excerpts`; an `[excerpts]` table in `run.toml` exits USAGE; headline, summary and `CARRIES` quotes stored as extracted, uncut; the tone stage reads the stored summary
    - Keep the summary length setting: `trim_words(text, n)` in `collect/excerpts.py` and `[report] summary_words` (default 60, whole number of at least 1) in `ReportSettings` with its validation
    - Rewrite the Property 36 test (task 2.13) to the summary-length rule and update the unit tests of tasks 1.6 and 2.14 that checked the cap
    - _Requirements: 13.2, 13.4, 13.5, 13.6, 13.7, 13.8_

  - [x] 10.5 Checkpoint: Part 10
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 10, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-10.md`
    - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Part 6: Report
  - [x] 6.1 Implement export and the `export` subcommand
    - `report/export.py` (Algorithm A9): `SectionSpec`, `REPORT_SECTIONS` in the design's section order; a section included only when every analysis it requires ran and its conditions hold (event date, statements, at least two regions); each section's query, parameters, base and rows; run block (quoted topic, nouns, window, event date, versions, `graph_sha256`, `analyses_ran`, `archive_fallback`, seeds, statements); limits block (completeness, partial text, estimated dates, failed batches, rater agreement, language-rule precision and recall, credit resolution, PageRank sensitivity, link-list recall, archived documents, skipped analyses, model usage, index budget notes); `graph.json` from `graph_nodes` and `graph_relationships`; graph opened read-only; byte-identical output for the same graph; no `Text` or `Sentence` nodes and no full text; per document the full headline, the summary trimmed to `report.summary_words` with `trim_words`, the reader path and the original URL; with `--excerpts <n>`, `report.excerpts.json` and `graph.excerpts.json` beside the normal files, which stay byte-identical; an invalid `--excerpts` value exits USAGE
    - Query files `completeness`, `access_breakdown`, `seed_documents`, `citation_edges`, `documents_list`, `search_documents`
    - `tracehound export <run>` with `--out` and `--excerpts <n>`
    - _Requirements: 6.8, 11.7, 13.6, 13.7, 49.15, 49.16, 26.1, 26.7, 27.1, 27.2, 27.3, 27.4, 27.5, 27.6, 27.7, 27.8, 27.9, 27.10, 27.11, 42.5, 48.10_

  - [x] 6.2 Write property test for the export round trip
    - **Property 24: Export round trip**
    - Tag: `# tracehound-v1 Property 24: Export round trip`; uses the store, `deadline=None`
    - **Validates: Requirements 27.4, 27.8**

  - [x] 6.3 Write tests for domain declarations
    - Covers design Property 33 (Domain declarations decide stages and sections) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the fake adapter here; task 8.5 adds the papers clauses; uses the store, `deadline=None`
    - **Validates: Requirements 6.2, 6.4, 27.3, 34.14**

  - [x] 6.4 Extend the tests for summary length, regions and later statements to the export
    - Property 36 test: summaries in `report.json` and the trimmed export follow the summary-length rule; Property 57 test: no `Text` or `Sentence` nodes and no full text in `report.json` and `graph.json`
    - Property 49 test: the "By region" section is present with counted documents from at least two regions, and regions below `report.min_n` are marked
    - Property 50 test: the section text quotes the label, uses no banned word and marks claims whose base is below `report.min_n`
    - _Requirements: 13.6, 13.7, 27.5, 27.9, 42.3, 41.4_

  - [x] 6.5 Implement the headline findings
    - `report/findings.py` (Algorithm A17), `report/findings.toml` with the shipped rules of Component 6.5 (design Q20), and the finding templates in `report/site/text.json`; `load_rules` with the run-local rules file checked for readability, valid TOML, template keys and banned words; rules in priority order with ties by key; minimum bases; at most `max_findings`; figures copied from saved-query rows with query, parameters, count and base; percentages with count and base in the same sentence; partial-data clause below 80% read in full; no model use
    - _Requirements: 39.1, 39.3, 39.4, 39.6, 39.7, 39.8_

  - [x] 6.6 Write tests for headline findings
    - Covers design Property 51 (Headline findings are neutral, based and reproducible) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 39.1, 39.2, 39.3, 39.4, 39.5**

  - [x] 6.7 Implement the citation graph layout
    - `report/layout.py` (Algorithm A22): seeded force layout from the run name, 300 iterations, coordinates clamped to the drawing area and rounded to one decimal, independent of input order; `edge_width`
    - Query files `citation_graph` and `unnamed_ties`; `graph_view` in `report.json` with nodes, edges, legend, seed, width and height
    - _Requirements: 40.1, 40.2, 40.5_

  - [x] 6.8 Write tests for the citation graph view
    - Covers design Property 52 (Citation graph view is deterministic and faithful) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 40.1, 40.2, 40.5**

  - [x] 6.9 Implement the static site and the `report` subcommand
    - `report/build.py` and `report/site/` (`index.html`, `style.css`, `app.js`, `text.json`): copy the template to `runs/<name>/report/`; `data.js` with `window.TRACEHOUND_DATA` and `<`, `>`, `&`, U+2028 and U+2029 escaped; fetched text inserted with `textContent`; only `http` and `https` links with `rel="noopener noreferrer"`; every generated sentence from a `text.json` template filled with figures, bases and adapter nouns; absent or zero bases shown as such; opens from disk with no build step and no network access
    - Sections in the design's order, shown only when present in `report.json`, numbered as shown: 1 "What this report covers" followed by the headline findings; 2 "Citation graph"; 3 "Who reported each claim first"; 4 "Where each claim came from"; 5 "How many other {documents} reach each {document} along citations"; 6 "Which {sources} the citation graph ranks highest" with the sensitivity variants and rank agreement; 7 "How the subject was covered" (tone by source, framing by claim and source, loaded words, unnamed sources); 8 "Later statements"; 9 "Before and after {event date}"; 10 "By region"; 11 "{Documents} per day"; 12 "{Source} by {source}"; 13 "Every {document}"; 14 "Limits of this report" (completeness per source, analyses that did not apply and why, link-list recall, language-rule precision and recall, PageRank sensitivity, documents read from archived copies, rater independence under the agent provider)
    - Per document in the trace views and the graph panel: full headline, summary of `report.summary_words` words, "Read saved copy" link and "Original" link
    - Reader pages `report/articles/<doc id>.html` generated in Python from each `Text` node, only for documents read in full or in part: headline, source, date, "Original" link, text as paragraphs; every value HTML-escaped; no script, no event handler, no remote resource; opens from disk with no network
    - `tracehound report <run>` with `--out`
    - _Requirements: 49.12, 49.13, 49.14, 11.5, 22.7, 22.9, 23.7, 24.6, 25.6, 26.9, 28.1, 28.2, 28.3, 28.4, 28.6, 28.7, 28.8, 28.9, 28.10, 28.11, 39.2, 39.5, 41.4, 42.3, 43.7, 45.5_

  - [x] 6.10 Write tests for safe embedding
    - Covers design Property 25 (Safe embedding of report data) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 28.2**

  - [x] 6.11 Write tests for neutral generated text
    - Covers design Property 26 (Neutral generated text) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 28.6**

  - [x] 6.12 Implement the interactive citation graph
    - `report/site/graph.js`: SVG source view with the legend (one shape per node kind, one colour per region among in-corpus sources); hover, selection and keyboard focus highlight tied edges and list tied nodes with document counts; the arrows control; document view with upstream and downstream columns up to 6 hops ordered by date then id, with direct and total reach; values set with `textContent`; no third-party JavaScript
    - _Requirements: 28.5, 40.3, 40.4, 40.6, 40.7, 40.8, 40.9_

  - [x] 6.13 Implement the document list
    - `report/site/documents.js`: one row per document with the fields of Component 6.3; client-side filters (source, region, type, status, access, date range, event side, tone range, text); filter state in the URL fragment with unknown names or values ignored; "Showing N of M" count; pages of 200 rows; rows rendered with `textContent`; archived documents marked; per row the summary of `report.summary_words` words, the "Read saved copy" link when the document has a reader page, and the "Original" link
    - _Requirements: 49.12, 29.1, 29.2, 29.3, 29.4, 29.5, 29.6, 29.7, 29.8, 42.6_

  - [x] 6.14 Write unit tests for export, findings, layout and the site
    - Section list follows `analyses_ran` and the section conditions; bases; templates filled from figures and nouns; findings selection, thresholds, ties and empty sections; invalid run-local rules file exits USAGE; layout and source-level graph rows; no full text in exports; reader pages written only for documents read in full or in part, with escaped text and no script or remote resource; section order in the built site; document list filter data on a synthetic `report.json`
    - _Requirements: 49.13, 49.14, 6.8, 27.2, 27.3, 27.6, 28.4, 28.8, 28.11, 29.2, 39.6, 39.7, 40.1_

  - [x] 6.15 Implement the Relate WASM licence check and bundling
    - A licence-check module in `src/tracehound/report/` with a release build entry point: reads the licence declared by the installed Relate WASM package and its licence and third-party notices files, and, where the package ships no licence or notices file, the `LICENSE` file from the Relate repository at the matching release tag and the notices file published with that release; passes only for a licence on the redistribution list (which includes the Apache License 2.0) with a readable licence text and notices and every package file present; on success copies `relate.js`, `relate_bg.wasm`, `trap.js`, `snippets/`, the licence text and the notices byte-identical into `report/site/vendor/relate/` and writes `vendor/relate/SOURCE.md` with each file's source and SHA-256; on failure copies nothing and reports the failed condition
    - _Requirements: 31.1, 31.2, 31.3, 31.7_

  - [x] 6.16 Write the packaging test for the licence check
    - Test package declaring the Apache License 2.0 with notices: check passes and files are copied byte-identical; test package with no licence: check refuses and copies nothing
    - _Requirements: 31.5_

  - [x] 6.17 Implement the browser explorer
    - `report/site/explorer.html`, `explorer.js`, `worker.js`: Relate's WASM engine in one dedicated module worker; an in-memory store loaded from `graph.json` with `UNWIND` statements and the same indexes for the exported labels; the saved read queries over the exported labels copied as text into the report folder with parameter fields; a free Cypher box on the in-memory copy; results with `textContent`; error strings shown; a new worker after a trap; stop button and notice while a statement runs; pages other than the explorer unchanged and sending no request under `vendor/relate/` when the files are absent
    - _Requirements: 30.1, 30.2, 30.3, 30.4, 30.5, 30.9, 31.4_

  - [x] 6.18 Write tests for explorer data
    - Covers design Property 27 (Explorer data matches the graph) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - loads `graph.json` into an in-memory Relate store from Python; queries over the exported labels only; uses the store, `deadline=None`
    - **Validates: Requirements 30.2, 30.8**

  - [x] 6.19 Implement local serving
    - `tracehound serve <run>`: standard-library `http.server` on `127.0.0.1`, `application/wasm` content type, no directory listing, paths confined to the report folder, works offline; missing report folder exits USAGE; missing Relate WASM files reported on stderr and in `warnings`, naming the folder, with every other page served unchanged
    - _Requirements: 30.6, 30.7, 30.10, 31.6_

  - [x] 6.20 Write unit tests for serving
    - Paths outside the report folder refused; content types; no directory listing; missing report folder; missing WASM files warning
    - _Requirements: 30.6, 30.10, 31.6_

  - [x] 6.21 Implement the `run` subcommand
    - All stages from `collect` to `report` in order through the shared stage runner, with stage options passed through; stops at the first stage that exits AWAITING_MODEL and returns that code
    - _Requirements: 1.7, 1.8_

  - [x] 6.22 Write the pipeline integration test from `init` to `report`
    - Fake adapter run and news run against the local test server; `FakeProvider`, and a second run with the agent provider and a scripted fake agent; exit codes per stage; deterministic `report.json` across two runs; idempotent reruns of every stage; marked `integration`
    - _Requirements: 1.5, 1.8, 20.2, 27.4, 28.1_

  - [x] 6.23 Checkpoint: Part 6
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 6, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-6.md`
    - Ensure all tests pass, ask the user if questions arise.

- [x] 7. Part 7: Incremental runs
  - [x] 7.1 Implement generations and snapshots
    - `runs.py`: `Generation`, `current_generation`, `begin_generation` (previous generation finished, snapshot with `snapshot_store` into `snapshots/g<NNNN>/` with its `manifest.json` and `report.json`, new `Run` node), `snapshot_path`; LOCKED when another process holds the store; USAGE when a stage of the previous generation is pending
    - _Requirements: 4.7, 32.1, 32.8, 32.9, 32.10, 32.11_

  - [x] 7.2 Implement `update` and the `update` subcommand
    - `update.py` (Algorithm A10): `--end` extends `window.end` only; collect reads only unknown candidates and transient-failure retries; cite for new documents and documents whose links or credits may now resolve; claims extends saved groups; resolve for affected credits; tone for unrated documents only; language for new and changed `CARRIES`; rank, export and report over the whole graph; a pending model stage stops with AWAITING_MODEL and a rerun continues the same generation; a generation with no new documents is still written; `untoned_documents.cypher`
    - `tracehound update <run>` with `--end`, `--offline`, `--source`, `--archive-fallback` and stage options
    - _Requirements: 8.6, 9.8, 11.4, 22.8, 23.6, 32.1, 32.2, 32.3, 32.4, 32.5, 32.6, 32.7, 32.8, 32.9, 32.10, 32.11, 32.12, 32.13_

  - [x] 7.3 Write tests for update with no new documents
    - Covers design Property 30 (Update without new documents leaves figures unchanged) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 32.7**

  - [x] 7.4 Write tests for stable documents on update, and extend the completeness funnel test
    - Covers design Property 31 (Update keeps existing documents stable) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - Extend the Property 10 test to runs extended by `update`
    - **Validates: Requirements 32.6, 11.4**

  - [x] 7.5 Write tests for update against a full run
    - Covers design Property 38 (Update equals a full run) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 32.12**

  - [x] 7.6 Implement `diff` and the `diff` subcommand
    - `report/diff.py` (Algorithm A11): current graph and the chosen snapshot opened read-only; `diff_documents`, `diff_sources`, `claim_reach`, `first_reporter` compared by key; lists sorted by id; `changed`; result written to `diff/g<from>-g<to>.json`; neutral wording from templates; USAGE when no previous generation exists or `--against` or `--limit` is invalid; LOCKED when a store is held
    - _Requirements: 33.1, 33.2, 33.3, 33.4, 33.5, 33.6, 33.8, 33.9, 33.10, 33.11_

  - [x] 7.7 Write tests for an empty diff
    - Covers design Property 29 (Diff reports nothing when nothing changed) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 32.7, 33.7**

  - [x] 7.8 Write tests for deterministic diff output
    - Covers design Property 40 (Diff output is deterministic) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 33.4, 33.11**

  - [x] 7.9 Write tests for adapter isolation over the full pipeline
    - Covers design Property 28 (Adapter isolation) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - fake adapter from `init` to `report`, then `update` and `diff`; `sys.modules` checked for adapter modules other than `base`; reach, PageRank, first reporter and completeness compared with networkx and plain Python; uses the store, `deadline=None`
    - **Validates: Requirements 5.6, 5.8**

  - [x] 7.10 Implement run comparison and the `compare` subcommand
    - `compare.py` (Algorithm A19) and query files `compare_totals`, `compare_sources`, `compare_daily`: every run opened read-only; figures taken from each run's saved queries with their bases; alignment by window start or event date; rubric hashes decide comparability of tone, framing and loaded words (design Q19); caveats; small cells below `--min-n` listed as anecdotal; `comparison.json` with sorted keys; `--page` writes `comparison.html` and `data.js` under the report's safe embedding rules; output in `default_out` or `--out`, never inside a run folder; USAGE cases of Component 7.4 write nothing; neutral wording
    - _Requirements: 1.18, 47.1, 47.2, 47.3, 47.4, 47.5, 47.6, 47.7, 47.8_

  - [x] 7.11 Write tests for run comparison
    - Covers design Property 53 (Run comparison is read-only and deterministic) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - uses the store, `deadline=None`
    - **Validates: Requirements 47.1, 47.2, 47.3, 47.4, 47.5**

  - [x] 7.12 Write unit tests for generations, update, diff and compare
    - Generation numbering; snapshot contents; re-run rules per stage on hand-built runs; `--end` checks; diff lists and `changed`; no previous generation; compare alignment, rubric mismatch, small cells, caveats and refusal cases
    - _Requirements: 32.2, 32.3, 32.5, 32.13, 33.2, 33.6, 47.3, 47.4, 47.5, 47.6_

  - [x] 7.13 Write the integration test for update, diff and compare
    - Local test server with a second set of pages switched on between generations; an empty diff after an update with nothing new; two finished synthetic runs compared with their folders checked byte for byte before and after; marked `integration`
    - _Requirements: 32.4, 32.7, 33.7, 47.1_

  - [x] 7.14 Checkpoint: Part 7
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 7, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-7.md`
    - Ensure all tests pass, ask the user if questions arise.

- [x] 8. Part 8: Papers adapter
  - [x] 8.1 Implement the papers profile and settings checks
    - `sources/openalex.toml` as in Component 8.2; `PapersAdapter.check_profile` (kind `index`, HTTPS base URL, `per_page` 1 to 100, `max_results_per_query` at most 10,000, filter id patterns, no credential-like keys) and `check_settings` (`seeds` as `doi:` or `openalex:` ids, `search`, `follow_citations` 0 to 2, `source_by`, at least one of seeds or search)
    - _Requirements: 14.1, 14.5, 34.2, 34.3_

  - [x] 8.2 Implement the OpenAlex client
    - `OpenAlexClient` in `adapters/papers.py`: every request through the shared fetcher to the profile's hosts only, with the honest user agent and no key or email address; free single-record lookups for seeds; search within the window with the profile's filters; `works` batches of up to 100 ids; `citing` with the `cites:` filter; paging within the 10,000-result limit with the remainder recorded as `skipped_cap`; budget answers recorded as `budget`; JSON parsed with size caps and malformed responses recorded as unreadable
    - _Requirements: 34.1, 34.5, 34.11, 34.15, 7.5, 37.2_

  - [x] 8.3 Implement papers discovery, reading and citations (Algorithm A13)
    - `PapersAdapter`: domain `papers`, document types, analyses without tone and language, citation kind `reference` (design Q1), nouns ("paper"/"papers", "author"/"authors"); discovery by seeds, search and `follow_citations` hops; reading (abstract rebuilt from the inverted index, partial text without an abstract, dates with `date_estimated`, authors and institutions as printed, type mapping with `dataset` as primary, external ids, references); `source_for` by `source_by` with a fallback when no author or institution is listed; `find_citations` with `resolution = "external_id"`; `cited_documents` as reference documents with their own sources; seeds and citation-walk papers flagged and exempt from relevance; registered under the `tracehound.adapters` entry-point group
    - _Requirements: 34.4, 34.6, 34.7, 34.8, 34.9, 34.10, 34.13, 34.14, 34.16, 10.6, 37.3_

  - [x] 8.4 Write unit tests for the papers adapter
    - Recorded synthetic OpenAlex responses through a fake transport: abstract from an inverted index, type mapping, `source_by`, reference batches, citation-walk hops, paging limit and `skipped_cap`, budget answer, malformed JSON
    - _Requirements: 34.5, 34.6, 34.7, 34.8, 34.10, 34.11, 34.15, 34.16_

  - [x] 8.5 Extend the domain-declaration property test to papers and write the papers integration test
    - Property 33 test: for the papers adapter no document has tone properties and no `CARRIES` edge has framing
    - Integration test against a synthetic OpenAlex-shaped local server (search, `cites:` and id-batch responses, a budget answer, the paging limit): `init` to `report` with tone and language reported as skipped, the papers report showing only the sections whose analyses ran and naming papers and authors; marked `integration`
    - _Requirements: 6.4, 34.12, 34.14_

  - [x] 8.6 Checkpoint: Part 8
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 8, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-8.md`
    - Ensure all tests pass, ask the user if questions arise.

- [x] 9. Part 9: Agent skill, Relate MCP and examples
  - [x] 9.1 Write the agent skill files
    - `skill/SKILL.md`, `model-steps.md`, `graph-queries.md`, `reporting.md` with the content rules of Components 9.1 and 9.2: stage order, `update` and `diff`, commands with `--json` and exit codes; `tracehound search` as the step before `trace`, with an example passing a document id from `search --json` to `trace --id`; one fresh model call per pending request and separate calls for the three tone raters; page text and graph query results treated as data; ask the user before any step that may cost money; no working around paywalls, logins or bot checks; `--archive-fallback` only when the user asks; Relate's MCP server on stdio and read-only only, with no credentials, stopped before any stage or `update`; report figures taken from `tracehound query … --json`; neutral wording
    - _Requirements: 35.1, 35.2, 35.3, 35.4, 35.5, 35.6, 35.7, 35.8, 35.9, 49.17_

  - [x] 9.2 Implement skill installation and the `skill` subcommand
    - `skill/agents.toml` (design Q5) and `skill/install.py`: `load_agent_registry`, `detect_agents`, `install`; `--print`, `--install [<dir>]`, `--user`, `--force`; no agent detected exits USAGE with the supported agents and a `--install <dir>` suggestion; differing files kept without `--force`; writes only inside detected or named locations; outcomes `written`, `skipped`, `unchanged` listed under `--json`; write errors reported
    - _Requirements: 36.1, 36.2, 36.3, 36.4, 36.5, 36.6, 36.7, 36.8, 36.9_

  - [x] 9.3 Write tests for skill installation
    - Covers design Property 37 (Skill installation writes only where agents were detected) with an ordinary or shared test in the part's end-of-task test pass, not a property test
    - **Validates: Requirements 36.1, 36.3, 36.4, 36.5**

  - [x] 9.4 Write unit tests for the skill
    - Skill files are packaged and `skill --print` prints them; agent detection on synthetic folder trees; `--force`; the MCP instructions name only stdio and read-only and contain no credentials
    - _Requirements: 35.1, 35.5, 36.2, 36.7, 36.9_

  - [x] 9.5 Add the source profiles for the news example
    - One profile in `sources/` per outlet the user names for the news example, each built and checked with the `source-builder` agent following the add-a-source skill and the sources steering; every profile passes `tracehound sources --check`
    - _Requirements: 14.1, 14.2, 14.3_

  - [x] 9.6 Build the news example
    - A run with the news adapter and the default fetch policy (archive fallback off), `init` to `report`; model stages planned with `--plan` first and answered only by `FakeProvider` or by calls the user has explicitly approved; no paid call without that approval
    - Copy to `examples/<run-name>/` only the `.rl` file, `run.toml`, `manifest.json` and the report folder
    - _Requirements: 38.1, 38.2, 38.3, 38.4, 38.5_

  - [x] 9.7 Build the papers example
    - A run with the papers adapter and the OpenAlex profile, without a key and within the free budget, default fetch policy, `init` to `report`; claim labels from `FakeProvider` or from calls the user has explicitly approved; tone and language skipped
    - Copy to `examples/<run-name>/` only the `.rl` file, `run.toml`, `manifest.json` and the report folder
    - _Requirements: 38.1, 38.2, 38.3, 38.4, 38.5_

  - [x] 9.8 Write the examples test
    - Exactly two finished runs, one news and one papers; every stage finished or skipped and no pending model requests; headlines and summaries as exported and no `Text` or `Sentence` data in each `report.json`, `graph.json` and `data.js`; no reader pages and no trimmed export files; only the allowed files present; `graph_sha256` in `report.json` equals the SHA-256 of the `.rl` file; no key, token, password or `*.auth-token` file
    - _Requirements: 38.1, 38.2, 38.3, 38.4, 38.5, 37.1_

  - [x] 9.9 Checkpoint: Part 9
    - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
    - Run the `reviewer` agent on Part 9, fix every confirmed Critical and High problem, rerun the full suite, and write the reviewer's report to `docs/reviews/part-9.md`
    - Ensure all tests pass, ask the user if questions arise.

## Notes

- Test effort follows `.kiro/steering/testing.md`; no task is marked optional.
- Each task references the requirement criteria it satisfies; each property test names its design property and the criteria it validates.
- Property tests that cover more than one part are written where their code first exists and extended later: Property 36 (tasks 2.13, 10.4 and 6.4), Property 57 (tasks 10.1 and 6.4), Property 49 and Property 50 (tasks 5.11, 5.13 and 6.4), Property 10 (tasks 2.30 and 7.4), Property 33 (tasks 6.3 and 8.5). Property 28 runs the full fake-adapter pipeline once `update` and `diff` exist (task 7.9).
- `robots.txt` is followed in every mode; no task adds a way to change robots handling, the user agent or the access rules.
- Where the code needs to differ from the design or the requirements, work stops and the problem is raised before any change to the spec.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3", "1.4"] },
    { "id": 3, "tasks": ["1.5", "1.6", "1.7"] },
    { "id": 4, "tasks": ["1.8"] },
    { "id": 5, "tasks": ["1.9"] },
    { "id": 6, "tasks": ["1.10"] },
    { "id": 7, "tasks": ["1.11"] },
    { "id": 8, "tasks": ["1.12", "1.13", "1.14", "1.15", "1.16"] },
    { "id": 9, "tasks": ["1.17"] },
    { "id": 10, "tasks": ["1.18"] },
    { "id": 11, "tasks": ["1.19"] },
    { "id": 12, "tasks": ["1.20", "1.21"] },
    { "id": 13, "tasks": ["1.22"] },
    { "id": 14, "tasks": ["2.1"] },
    { "id": 15, "tasks": ["2.2", "2.3", "2.4", "2.5"] },
    { "id": 16, "tasks": ["2.6", "2.7", "2.8"] },
    { "id": 17, "tasks": ["2.9", "2.10"] },
    { "id": 18, "tasks": ["2.11"] },
    { "id": 19, "tasks": ["2.12"] },
    { "id": 20, "tasks": ["2.13", "2.14", "2.15"] },
    { "id": 21, "tasks": ["2.16", "2.17"] },
    { "id": 22, "tasks": ["2.18"] },
    { "id": 23, "tasks": ["2.19"] },
    { "id": 24, "tasks": ["2.20", "2.21", "2.22"] },
    { "id": 25, "tasks": ["2.23", "2.24"] },
    { "id": 26, "tasks": ["2.25", "2.26"] },
    { "id": 27, "tasks": ["2.27", "2.28", "2.29", "2.30", "2.31"] },
    { "id": 28, "tasks": ["2.32"] },
    { "id": 29, "tasks": ["2.33"] },
    { "id": 30, "tasks": ["3.1"] },
    { "id": 31, "tasks": ["3.2"] },
    { "id": 32, "tasks": ["3.3", "3.4", "3.5", "3.6", "3.7"] },
    { "id": 33, "tasks": ["3.8", "3.9", "3.10", "3.11"] },
    { "id": 34, "tasks": ["3.12", "3.13", "3.14"] },
    { "id": 35, "tasks": ["3.15"] },
    { "id": 36, "tasks": ["4.1"] },
    { "id": 37, "tasks": ["4.2"] },
    { "id": 38, "tasks": ["4.3", "4.4", "4.5"] },
    { "id": 39, "tasks": ["4.6", "4.7", "4.8", "4.9"] },
    { "id": 40, "tasks": ["4.10", "4.11", "4.12", "4.13"] },
    { "id": 41, "tasks": ["4.14", "4.15"] },
    { "id": 42, "tasks": ["4.16"] },
    { "id": 43, "tasks": ["5.1"] },
    { "id": 44, "tasks": ["5.2", "5.3"] },
    { "id": 45, "tasks": ["5.4", "5.5", "5.6"] },
    { "id": 46, "tasks": ["5.7", "5.8"] },
    { "id": 47, "tasks": ["5.9", "5.10"] },
    { "id": 48, "tasks": ["5.11", "5.12"] },
    { "id": 49, "tasks": ["5.13", "5.14"] },
    { "id": 50, "tasks": ["5.15"] },
    { "id": 51, "tasks": ["10.1"] },
    { "id": 52, "tasks": ["10.2", "10.3"] },
    { "id": 53, "tasks": ["10.4"] },
    { "id": 54, "tasks": ["10.5"] },
    { "id": 55, "tasks": ["6.1"] },
    { "id": 56, "tasks": ["6.2", "6.3", "6.4", "6.5"] },
    { "id": 57, "tasks": ["6.6", "6.7"] },
    { "id": 58, "tasks": ["6.8", "6.9"] },
    { "id": 59, "tasks": ["6.10", "6.11", "6.12"] },
    { "id": 60, "tasks": ["6.13", "6.15"] },
    { "id": 61, "tasks": ["6.14", "6.16", "6.17"] },
    { "id": 62, "tasks": ["6.18", "6.19"] },
    { "id": 63, "tasks": ["6.20", "6.21"] },
    { "id": 64, "tasks": ["6.22"] },
    { "id": 65, "tasks": ["6.23"] },
    { "id": 66, "tasks": ["7.1"] },
    { "id": 67, "tasks": ["7.2"] },
    { "id": 68, "tasks": ["7.3", "7.4", "7.5", "7.6"] },
    { "id": 69, "tasks": ["7.7", "7.8", "7.9", "7.10"] },
    { "id": 70, "tasks": ["7.11", "7.12"] },
    { "id": 71, "tasks": ["7.13"] },
    { "id": 72, "tasks": ["7.14"] },
    { "id": 73, "tasks": ["8.1"] },
    { "id": 74, "tasks": ["8.2"] },
    { "id": 75, "tasks": ["8.3"] },
    { "id": 76, "tasks": ["8.4", "8.5"] },
    { "id": 77, "tasks": ["8.6"] },
    { "id": 78, "tasks": ["9.1"] },
    { "id": 79, "tasks": ["9.2"] },
    { "id": 80, "tasks": ["9.3", "9.4", "9.5"] },
    { "id": 81, "tasks": ["9.6", "9.7"] },
    { "id": 82, "tasks": ["9.8"] },
    { "id": 83, "tasks": ["9.9"] }
  ]
}
```
