# Implementation Plan: more-adapters

## Overview

Three adapters on the existing adapter interface, each with its source profile and one end-to-end test on synthetic responses. Every Python command runs through `.venv/Scripts/python -m …`.

## Tasks

- [x] 1. Courts adapter on CourtListener
  - [x] 1.1 Add the token header and the API exception to the shared fetcher
    - `Fetcher.fetch(..., authorization=None)`: sent only for `api` requests, dropped on a cross-host redirect, never cached; token-authenticated `api` requests follow the API's terms instead of robots.txt
    - _Requirements: 1.3_
  - [x] 1.2 Implement `CourtsAdapter`, `CourtListenerClient` and `sources/courtlistener.toml`
    - Seeds, search, cited and citing hops with caps; cached records as payloads; rulings read in part; `reference` citations by external id; missing token exits USAGE
    - _Requirements: 1.1, 1.2, 1.3_
  - [x] 1.3 Write the courts tests
    - Settings checks; missing token is USAGE with no request; end-to-end run on a fake transport with token isolation
    - **Property 1: Token isolation**
    - **Property 2: Missing token stops before any request**
    - **Property 3: References resolve by external id**
    - **Validates: Requirements 1.1, 1.2, 1.3**

- [x] 4. User-set API limits and the declared API rule
  - [x] 4.1 Add `ApiLimits` and `api_limits` to the adapter base, `collect.max_wait_seconds` to the run settings, the wait cap on 429 and 503, and the `api_terms` flag in the fetcher
    - _Requirements: 1.3_
  - [x] 4.2 Use the limits in the courts and papers clients; declare `access_rule` and the free-plan limits in `sources/courtlistener.toml`; add the limits steps to the agent skill
    - _Requirements: 1.3_
  - [x] 4.3 Write the limits tests
    - **Property 4: Waiting is bounded by the user's settings**
    - **Property 5: robots.txt applies unless the API rule is declared**
    - **Validates: Requirements 1.3**

- [x] 2. Web publication kinds
  - [x] 2.1 Accept `blog`, `newsletter` and `press office`, with press office documents as primary documents
    - _Requirements: 2.1, 2.2_
  - [x] 2.2 Write the kinds tests
    - _Requirements: 2.1, 2.2_

- [x] 3. Wikipedia adapter
  - [x] 3.1 Implement `WikiAdapter` and `sources/wikipedia_en.toml`
    - `/wiki/` pages only; paragraphs, last-edited date, reference links and links between collected articles
    - _Requirements: 3.1_
  - [x] 3.2 Write the Wikipedia test
    - End-to-end run on synthetic article pages
    - _Requirements: 3.1_

- [x] 6. Standard file format, Wikipedia dates and rate limits from the user
  - [x] 6.1 Implement the files adapter, its profile, the imported claims and tone hooks, and the nouns hook
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7_
  - [x] 6.2 Write the files adapter tests
    - **Property 6: Files import keeps every valid line**
    - **Validates: Requirements 5.1, 5.2, 5.3, 5.4, 5.5**
  - [x] 6.3 Date Wikipedia articles by page creation
    - _Requirements: 6.1, 6.2_
  - [x] 6.4 Remove rate-limit numbers from profiles and update the agent skill for general use
    - _Requirements: 7.1, 7.2, 7.3_
  - [x] 6.5 Rebuild the news example through the files adapter
    - _Requirements: 5.1, 5.4_

- [x] 5. Checkpoint
  - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass

- [x] 7. Related documents
  - [x] 7.1 Add the `shared_references` and `co_cited` queries, the exporter's `related` section and the two lists in the story panel
    - _Requirements: 8.1, 8.2, 8.3_
  - [x] 7.2 Write the related-documents tests
    - **Property 7: Related-document counts match the graph**
    - **Validates: Requirements 8.1, 8.2, 8.4**

- [x] 8. Co-citation ranking for papers
  - [x] 8.1 Add the `rank` and `max_rank_queries` settings and the co-citation scoring in papers discovery
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5_
  - [x] 8.2 Write the ranking tests
    - **Property 8: Ranking is deterministic and complete**
    - **Validates: Requirements 9.1, 9.2, 9.3**

- [x] 9. Citation purpose for papers
  - [x] 9.1 Add `sources/semanticscholar.toml`, the `citation_details` hook, the `set_cites_purpose` write and its call in the `cite` stage
    - _Requirements: 10.1, 10.2, 10.3, 10.6_
  - [x] 9.2 Add `reliance_upstream`, `reliance_reach` and `purpose_counts`, the export and limits entries, and the reliance figures on the report
    - _Requirements: 10.4, 10.5, 10.6_
  - [x] 9.3 Write the citation-purpose tests
    - **Property 9: Reliance is a subset of all citations**
    - **Validates: Requirements 10.1, 10.2, 10.3, 10.4, 10.5**

- [x] 10. Checkpoint
  - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
- [x] 11. Trace from one link
  - [x] 11.1 Implement `collect/autoprofile.py` with the access checks, and automatic profiles for linked outlets during `collect`
    - _Requirements: 11.3, 11.4, 11.5_
  - [x] 11.2 Build the Outlet_Registry with at least 20 checked profiles and load it when a news run names no sources
    - _Requirements: 11.2, 11.6_
  - [x] 11.3 Add the `trace` subcommand
    - _Requirements: 11.1, 11.7_
  - [x] 11.4 Write the trace tests
    - **Property 10: Automatic profiles respect access rules**
    - **Validates: Requirements 11.1, 11.3, 11.4, 11.5, 11.7**

- [x] 12. Checkpoint
  - Run the full suite with `.venv/Scripts/python -m pytest -q` and make it pass
- [x] 13. Fixes from the first live news run
  - [x] 13.1 Treat linked government and investor-relations domains as primary sources, not outlets
    - _Requirements: 11.3_
  - [x] 13.2 Repair the registry profiles that list nothing (USA Today, the Washington Post, ABC News)
    - _Requirements: 11.6_
- [x] 14. Relevance options on trace
  - [x] 14.1 Add `--keyword` and `--prefilter` / `--no-prefilter` to `trace`, report prefilter skips, and add subject and alias guidance to the agent skill
    - _Requirements: 11.1, 11.8_
- [x] 15. Link citations from the article body only
  - [x] 15.1 Take news link citations only from links in the extracted article body, and drop app, share, shortener and search links
    - _Requirements: 11.3_
- [x] 16. Merging claims that state the same thing
  - [x] 16.1 Add the merge request, its prompt and answer check, and the merge of CARRIES into the kept claim
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5_
- [x] 17. Property-based tests for the correctness properties
  - [x] 17.1 Run every property test with the full example count and fix any failure
    - **Property 7: Related-document counts match the graph**
    - **Property 8: Ranking is deterministic and complete**
    - **Property 9: Reliance is a subset of all citations**
    - **Property 10: Automatic profiles respect access rules**
    - **Validates: Requirements 8.4, 9.1, 9.2, 9.3, 10.4, 11.4, 11.5**
## Notes

- The courts adapter needs the user's own CourtListener token in the environment; the live check runs only when it is set.
- Each adapter can be removed by deleting its module, its profile and its entry point; the core does not import it.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "2.1", "3.1"] },
    { "id": 1, "tasks": ["1.2", "2.2", "3.2"] },
    { "id": 2, "tasks": ["1.3", "4.1"] },
    { "id": 3, "tasks": ["4.2"] },
    { "id": 4, "tasks": ["4.3", "6.1", "6.3", "6.4"] },
    { "id": 5, "tasks": ["6.2", "6.5"] },
    { "id": 6, "tasks": ["7.1", "8.1", "9.1"] },
    { "id": 7, "tasks": ["7.2", "8.2", "9.2"] },
    { "id": 8, "tasks": ["9.3"] },
    { "id": 9, "tasks": ["10"] },
    { "id": 10, "tasks": ["11.1"] },
    { "id": 11, "tasks": ["11.2", "11.3"] },
    { "id": 12, "tasks": ["11.4"] },
    { "id": 13, "tasks": ["12"] },
    { "id": 14, "tasks": ["13.1", "13.2"] },
    { "id": 15, "tasks": ["14.1"] },
    { "id": 16, "tasks": ["15.1"] },
    { "id": 17, "tasks": ["16.1"] },
    { "id": 18, "tasks": ["17.1"] }
  ]
}
```