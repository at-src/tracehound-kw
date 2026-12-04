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
- **robots.txt**: CourtListener's robots.txt closes its web pages to unnamed agents and points programs to its REST API, whose documentation asks for token authentication. The profile declares `[api] access_rule = "api_terms"` and names the documentation in `terms_url`. Only with that declaration, and only for `api` requests carrying the user's token, the fetcher does not consult robots.txt; a token alone is not enough, and every page request still follows robots.txt. tracehound reads none of CourtListener's web pages.
- **Rate limits**: never stated in a profile. The profile names the API's terms page in `terms_url`; the agent reads it, states the limits to the user and sets `min_interval_seconds`, `max_per_hour` and `max_per_run` in the run's `[adapter]` table as the user confirms. Without them the profile's polite default spacing applies. The client stops at `max_per_run` and records the rest as `budget`.
- **Waiting**: on a 429 or 503 the fetcher waits as long as `Retry-After` asks, up to `collect.max_wait_seconds` (default 300) and `collect.max_retries` times. A longer wait, or a refusal after the retries, stops the host with outcome `budget` and a reason naming the wait; collect exits PARTIAL and the user decides whether to continue with `update`. The agent skill tells the agent to find the published limits, state them and the time they imply to the user, follow the user's choice, and ask before waiting.- **Discovery**: seeds (`cluster:<id>`), search (`search = true`, subject name and aliases within the window, `max_results`), cited rulings (`follow_references` hops, the `max_references` most cited per ruling, looked up 40 opinion ids per call), citing rulings (`follow_citations` hops, `max_citing` per ruling, most cited first, within the window, optionally limited to `courts`).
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

### Component 4: Files adapter (`src/tracehound/adapters/files.py`, `sources/files.toml`)

The standard surface for any data that fits the pattern. A run names a folder in `[adapter] folder`; nothing is fetched.

`documents.jsonl` holds one JSON object per line:

| Field | Required | Meaning |
|---|---|---|
| `url` or `id` | one of them | The document's address, or the data's own id |
| `title`, `date`, `source` | yes | Headline or title, `YYYY-MM-DD`, publishing source key |
| `summary`, `text`, `type`, `date_estimated`, `authors` | no | As for any document |
| `cites` | no | List of `{"url" or "id" or "source", "kind", "evidence"}`; kind is `link`, `credit`, `first_credit` or `reference` |
| `claims` | no | List of `{"key", "label"}` the document carries |
| `tone` | no | Three rater scores from -2 to +2, `null` for a missing score |

`sources.jsonl` holds `{"key", "name", "region", "kind", "domains"}` per line; `domains` lets a link to a source's site resolve to that source.

- **Documents**: the document id is tracehound's id for the `url`, or for `files:<id>` when only `id` is given; `id` is also the external id `files:<id>`, so `{"id": ...}` citations resolve by external id. With `text` of at least `collect.min_full_text_chars` the document is read in full; otherwise it is read in part from title, summary and text.
- **Sources**: `source_for` returns the row from `sources.jsonl`, or the key as its name. Every source in `sources.jsonl` is offered to the citation core as a named source (the `shipped_sources` hook), so credits to sources that publish nothing in the data still resolve.
- **Citations**: `cites` entries become raw citations; the citation core resolves them as for any adapter.
- **Sentences**: a `claims` or `cites` entry may give `sentence`, the index of the sentence it is in (0 is the title, then the sentences of `text`, or of `summary` when there is no text). A credit without it is tied to the title. A claim without it is unplaced: it counts for reach and first carrier, but no framing is measured and no credit resolves through it, since its position is not known.
- **Imported analyses**: optional adapter hooks `imported_claims(run_dir)` and `imported_tone(run_dir)`. When the claims hook returns rows, the claims stage writes `Claim` and `CARRIES` from them and asks no model; when the tone hook returns rows, the tone stage writes the three rater scores, their median, spread and agreement. Both stages report `"imported": true`. Without these fields the stages run as usual.
- **Nouns**: `[adapter] nouns = {document = ["story", "stories"], source = ["outlet", "outlets"]}`, read through the optional `nouns_for(settings)` hook; the default is document and source.
- **Domain**: `files`; tone and language apply to it.
- **Limits**: a line that is not JSON or lacks a required field is counted unreadable with its reason; a file larger than `collect.max_listing_bytes` is refused.

### Component 5: Wikipedia page-creation dates

`read` fetches `/wiki/<title>?action=info`, which Wikipedia's robots.txt allows (unlike `/w/` paths), and reads the "Date of page creation" row. A missing or unreadable date leaves the article undated.

### Component 6: Related documents (`graph/queries/shared_references.cypher`, `graph/queries/co_cited.cypher`, `report/site_data.py`, `report/site/explore.js`)

Two read queries over `CITES`. `shared_references`: `MATCH (d:Document {id:$id})-[:CITES]->(x)<-[:CITES]-(o:Document {counted:true}) WHERE o <> d` grouped by `o`, returning `id`, `shared` (count of distinct `x`) and `items` (sorted ids, documents by id and sources by key). `co_cited`: `MATCH (d:Document {id:$id})<-[:CITES]-(c:Document {counted:true})-[:CITES]->(o:Document) WHERE o <> d` grouped by `o`, returning `id`, `together` (count of distinct `c`) and `citing` (sorted ids). Both order by the count descending then id, and take `$limit`.

The exporter adds a `related` section built from one run of each query per counted document with `$limit = 5`; `site_data.py` copies it into the story entries of `site-data.js` (`rs` and `rc`, each a list of `[id, count, items]`). The story panel renders the two lists after "Cited by", with each item a button that opens that document or source.

### Component 7: Co-citation ranking (`adapters/papers.py`)

New settings `rank` (`cocitation` default, `cited_by`) and `max_rank_queries` (default 200). Discovery keeps the roots' records. For a reference candidate `r` of a frontier work: `cited(r)` is the number of roots whose `referenced_works` hold `r`; `coupling(r)` is the size of the intersection of `r.referenced_works` and the union of the roots' `referenced_works`; `cocited(r)` is the sum over roots of OpenAlex's `meta.count` for `filter=cites:<r>,cites:<root>&per_page=1`. A citing candidate `c` scores `citing(c)` (roots in `c.referenced_works`) plus `coupling(c)` plus `cocited(c) * (1 + ln(1 + 4 / t))`, `t = max(1, current year - publication year)` with the year taken from the run's window end so results do not depend on the clock. Each count request goes through `OpenAlexClient._get` and the user's limits; once `max_rank_queries` is used, `cocited` is 0 and the method report notes how many candidates were scored without it. Sort key: `(-score, -cited_by_count, work id)`. `cited_by` keeps the existing sort.

### Component 8: Citation purpose (`adapters/papers.py`, `sources/semanticscholar.toml`, queries, report)

`sources/semanticscholar.toml` is an API profile for `api.semanticscholar.org` (no rate-limit numbers; the user sets them in `[adapter]` as for OpenAlex), with `[api] key_env = "SEMANTIC_SCHOLAR_API_KEY"` sent as the `x-api-key` header only when set. The host serves no robots.txt (404), so the fetcher's normal rules allow it.

The papers adapter gains an optional hook `citation_details(documents, fetcher, settings) -> list[CitationDetail]`, called by the `cite` stage after reference citations are written, only when the adapter defines it. For each counted paper with a DOI (or an arXiv id, read as `ARXIV:<id>`) it requests `/graph/v1/paper/DOI:<doi>/references?fields=contexts,intents,isInfluential,externalIds&limit=1000` once (cached per generation like other `api` responses), and matches each returned `citedPaper.externalIds` DOI or ArXiv against the paper's reference citations (DOIs lowercased; arXiv ids also as `10.48550/arxiv.<id>`). `CitationDetail(from_id, to_id, purpose, influential, contexts)` rows are written with a new write query `set_cites_purpose` (keyed on from, to and kind `reference`) setting `purpose`, `influential`, `contexts` and `purpose_from`. Unmatched relationships keep `purpose` null.

`reliance_upstream` and `reliance_reach` are copies of `upstream` and `reach` that follow only `CITES` with `any(p IN r.purpose WHERE p IN ['methodology','result'])`. `purpose_counts` returns counted reference citations with purpose and with purpose null. The exporter adds these to the papers sections and the limits block; the claim panel of `index.html` shows "N of them for method or results" after the reach figures and "purpose unknown for M" when M > 0. Citing sentences are stored and exported as data, shown only through `textContent`, and never sent to a model.
### Component 9: Trace from one link (`cli.py`, `adapters/news.py`, `collect/autoprofile.py`, `src/tracehound/sources/news/`)

`collect/autoprofile.py` builds a profile dict for a domain: fetch `https://<domain>/robots.txt` and the homepage through the shared fetcher; take `Sitemap:` lines, `<link rel="alternate" type="application/rss+xml|atom+xml">` hrefs on the homepage, and `/news-sitemap.xml` and `/sitemap_news.xml` when they return XML and robots.txt allows them; read the name from `og:site_name` or `<title>`; set `kind = "newspaper"` and `region = null` unless known. A domain is refused when robots.txt disallows `/`, when robots.txt holds a comment naming AI or machine-learning use as not permitted, or when `/ai.txt` or `/.well-known/tdmrep.json` declares a reservation; refusals return a reason instead of a profile. Auto_Profiles are written to `runs/<run>/sources/<key>.toml` and loaded with the run's profiles.

The Outlet_Registry is a package data folder loaded when `sources.include` is empty and `run.adapter = "news"`. Its profiles are generated once with `autoprofile`, checked by `sources --check` and a live smoke test, and reviewed by hand.

During `collect`, after the first discovery and extraction pass, the news adapter collects the domains linked from collected documents that match no profile, builds Auto_Profiles for them (at most `collect.max_auto_profiles`, default 20), and runs discovery for the new profiles in the same generation. `trace` in `cli.py` reads the seed, derives name, topic, subject and window, writes `run.toml` with `run.adapter = "news"`, `sources.include = []` and `[adapter] seeds = [<url>]`, and calls the same code as `run`.
## Data Models

No new node or relationship types. Courts and Wikipedia use `Source`, `Document`, `CITES` (kinds `reference` and `link`), `Text` and `Sentence` as in the main design.

## Correctness Properties

### Property 1: Token isolation

For every courts run, the token appears only in the `Authorization` header of requests to the API host, and in no file of the run folder.

**Validates: Requirements 1.3**

### Property 2: Missing token stops before any request

For a courts run whose `token_env` variable is unset, `collect` exits USAGE naming the variable and sends no request.

**Validates: Requirements 1.3**

### Property 4: Waiting is bounded by the user's settings

For every 429 or 503 answer, the fetcher waits at most `collect.max_wait_seconds` per try and at most `collect.max_retries` tries; a longer requested wait stops the host with outcome `budget` and a reason naming the wait.

**Validates: Requirements 1.3**

### Property 5: robots.txt applies unless the API rule is declared

A request skips robots.txt only when it is an `api` request carrying the user's token from a profile that declares `access_rule = "api_terms"`; every other request, and every page request, follows robots.txt.

**Validates: Requirements 1.3**

### Property 6: Files import keeps every valid line

For every folder of documents, each valid line becomes one Document with its date, source and citations, and each invalid line is counted unreadable with its reason; loading the same folder again leaves the graph unchanged.

**Validates: Requirements 5.1, 5.2, 5.3, 5.5**

### Property 3: References resolve by external id

For courts and papers runs, every `CITES` edge written for a reference has kind `reference` and resolution `external_id`, and connects two collected documents.

**Validates: Requirements 1.2**

### Property 7: Related-document counts match the graph

For every Graph and document id, the rows of `shared_references` and `co_cited` equal the counts and ids computed in Python from the list of `CITES` relationships.

**Validates: Requirements 8.1, 8.2, 8.4**

### Property 8: Ranking is deterministic and complete

For every set of OpenAlex records, ranking the same candidates twice gives the same order, every candidate keeps its place in the result whatever the input order, and with `rank = "cited_by"` the order equals the earlier `cited_by_count` order.

**Validates: Requirements 9.1, 9.2, 9.3**

### Property 9: Reliance is a subset of all citations

For every Graph, `reliance_reach` and `reliance_upstream` of a document never exceed `reach` and `upstream`, and equal them when every reference citation has purpose `methodology` or `result`.

**Validates: Requirements 10.4**
### Property 10: Automatic profiles respect access rules

For every robots.txt, homepage and opt-out file, an Auto_Profile is returned only when robots.txt allows the homepage and no AI-use reservation is declared, and every listing it records is allowed by that robots.txt.

**Validates: Requirements 11.4, 11.5**
## Error Handling

- A budget answer (429) stops discovery for the profile, notes it in the method report, and leaves the rest for a later `update`.
- A malformed response or a cached record that cannot be read is recorded as unreadable.
- A Wikipedia page that cannot be parsed is recorded as unreadable.

## Testing Strategy

Each adapter has one end-to-end unit test through the CLI (`init` then `run`) on a fake transport with synthetic responses, plus table checks of its settings. The courts tests also check token isolation and the missing-token refusal. No test touches the network.