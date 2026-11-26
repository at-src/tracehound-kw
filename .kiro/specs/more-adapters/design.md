# Design Document: more-adapters

## Overview

Three more domains plug into the adapter interface in `adapters/base.py` without changes to the core: US court rulings (`courts`), Wikipedia articles (`wiki`), and three more source kinds for the news adapter (`blog`, `newsletter`, `press office`). Each adapter is registered under the `tracehound.adapters` entry-point group and ships one source profile in `sources/`.

The courts and papers adapters share one shape: an index API returns full records in listing responses, the record is cached in the run's fetch cache and handed to `read` through `Candidate.payload_path`, and the record's cited ids become `reference` citations resolved by external id. A citation to a record that was not collected is not written, so the graph holds the collected documents and the citations among them.

## Architecture

```mermaid
flowchart LR
  S[seeds or search] --> D[discover]
  D -->|cited records, n hops| D
  D -->|citing records, n hops| D
  D --> C[Candidate + cached record]
  C --> R[read]
  R --> E[ExtractedDocument with references]
  E --> F[find_citations: reference, external_id]
  F --> G[(Relate graph)]
```

## Components and Interfaces

### Component 1: Courts adapter (`src/tracehound/adapters/courts.py`, `sources/courtlistener.toml`)

- **Index**: CourtListener's v4 search API (`type=o`), which returns per ruling the cluster id, case name, court, filing date, citations, syllabus, cite count and, per opinion, its id, a text snippet and the ids of the opinions it cites. Coverage is US federal and state courts.
- **Token**: the user's own free API token, read from the environment variable named by `[adapter] token_env` (default `COURTLISTENER_API_TOKEN`). A missing token exits USAGE naming the variable before any request. The token is passed to the shared fetcher as an `Authorization` header for `api` requests only, sent only to the API host (dropped on a redirect to another host), and never cached, logged or written to the run folder.
- **robots.txt**: CourtListener's robots.txt disallows crawling by unnamed agents and points to its REST API instead. A token-authenticated `api` request, made with a token the service issued to the user, follows the API's terms and rate limits; every other request, including every page request, still follows robots.txt.
- **Discovery**: seeds (`cluster:<id>`), search (`search = true`, subject name and aliases within the window, `max_results`), cited rulings (`follow_references` hops, the `max_references` most cited per ruling, looked up 40 opinion ids per call), citing rulings (`follow_citations` hops, `max_citing` per ruling, most cited first, within the window, optionally limited to `courts`).
- **Model**: Source = court (`court_<id>`, kind `court`, region `US`); Document = ruling (opinion cluster), type `opinion`, URL `https://www.courtlistener.com/opinion/<cluster>/`, external ids `courtlistener:cluster:<id>` and `courtlistener:opinion:<id>` per opinion; text = syllabus and opinion snippets (read in part).
- **Nouns**: ruling/rulings, court/courts.

### Component 2: Wikipedia adapter (`src/tracehound/adapters/wiki.py`, `sources/wikipedia_en.toml`)

- **Reading**: the public `/wiki/<title>` page through the shared fetcher, which follows Wikipedia's robots.txt (`/w/` and `/api/` are not used). Seeds are article titles; `language` defaults to `en`.
- **Model**: Source = the wiki (`wikipedia_en`); Document = article, type `article`, dated by the "last edited" date in the page footer; text = the article's paragraphs with reference markers removed.
- **Citations**: every external link in the reference list is a `link` citation, resolved by the citation core to the cited site's Source by host or to a collected document; links to other collected articles join the articles.
- **Nouns**: article/articles, wiki/wikis.

### Component 3: Web publication kinds (`src/tracehound/adapters/news.py`)

- `NEWS_KINDS` adds `blog`, `newsletter` and `press office`; discovery, fetch policy and completeness are the news adapter's.
- A press office's documents get type `primary`: stories cite them, and they are not counted in coverage figures.

## Data Models

No new node or relationship types. Courts and Wikipedia use `Source`, `Document`, `CITES` (kinds `reference` and `link`), `Text` and `Sentence` as in the main design.

## Correctness Properties

### Property 1: Token isolation

For every courts run, the token appears only in the `Authorization` header of requests to the API host, and in no file of the run folder.

**Validates: Requirements 1.3**

### Property 2: Missing token stops before any request

For a courts run whose `token_env` variable is unset, `collect` exits USAGE naming the variable and sends no request.

**Validates: Requirements 1.3**

### Property 3: References resolve by external id

For courts and papers runs, every `CITES` edge written for a reference has kind `reference` and resolution `external_id`, and connects two collected documents.

**Validates: Requirements 1.2**

## Error Handling

- A budget answer (429) stops discovery for the profile, notes it in the method report, and leaves the rest for a later `update`.
- A malformed response or a cached record that cannot be read is recorded as unreadable.
- A Wikipedia page that cannot be parsed is recorded as unreadable.

## Testing Strategy

Each adapter has one end-to-end unit test through the CLI (`init` then `run`) on a fake transport with synthetic responses, plus table checks of its settings. The courts tests also check token isolation and the missing-token refusal. No test touches the network.