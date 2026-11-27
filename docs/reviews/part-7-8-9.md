# Review: Parts 7, 8, 9 and the further adapters

Scope: `git diff 43f91da..HEAD -- src`. Critical and High findings only. No Critical findings. No Cypher built by string formatting, and the CourtListener token does not reach logs, cache metadata or payload files.

## High, fixed

1. **Retries on update never ran.** `known_from_graph` matched reasons against status codes, which the graph does not store, and the fetch cache handed back the cached failure. Fix: retry on the outcome (`timeout`, `network`, `budget`, `http_error`); a cached transient failure from an earlier generation is fetched again. Tests: `test_known_from_graph_retries_only_transient_failures`, `test_transient_cache_entries_are_fetched_again_in_a_later_generation`.
2. **API answers were cached across generations.** `update` would get generation-1 search results. Fix: `api` responses are cached per generation, like listings.
3. **The token could follow a `next` link.** Fix: `next` is followed only when it starts with the API's own HTTPS search endpoint, and the redirect handler drops `Authorization` when scheme, host or port changes.
4. **The papers payload file name came from fetched input.** Fix: a work id must match `^W\d{1,12}$`.
5. **Malformed records could abort collect or loop.** Fix: counts are type-checked, `document()` errors become an unreadable record, and paging stops on an empty page or a `next` URL already seen.

## High, open

6. **Wikipedia dates.** An article is dated by its last-edited date, so for a past window most articles fall outside it, and timeline figures use edit dates. The date rule needs a decision in the spec: no date (undated, kept), or the first revision date through a route robots.txt allows.