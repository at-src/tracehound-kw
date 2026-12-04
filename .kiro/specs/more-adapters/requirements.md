# Requirements Document

## Introduction

tracehound traces claims through dated documents that cite each other. Version 1 ships two adapters: news and papers. This spec collects further adapters for other kinds of dated, citing documents. Each adapter plugs into the existing adapter interface in `adapters/base.py`, so the core (graph store, citations, tracing, reach, PageRank, report) stays unchanged.

This document is an outline. Each adapter will be specified in detail, with its design and tasks, before it is built. It is built after the papers adapter.

## Glossary

- **Adapter**: A domain module implementing the adapter interface in `adapters/base.py`.
- **Courts_Adapter**: An adapter for court rulings and legal opinions, reading a public case-law index.
- **Web_Publication_Kinds**: Source kinds for blogs, newsletters and press offices, read with the news adapter's listing readers.
- **Wikipedia_Adapter**: An adapter for Wikipedia articles and the references they cite.
- **Files_Adapter**: An adapter that reads documents, sources, citations and optional claims and tone from plain JSON Lines files.
- **Access_Token**: A credential a user obtains from a data service and supplies through an environment variable; tracehound never ships one.
- **Shared_References**: For two documents, the documents and sources that both cite (bibliographic coupling).
- **Co_Citation**: For two documents, the counted documents that cite both.
- **Citation_Purpose**: The reasons a citing paper gives for a reference, as labelled by the Semantic Scholar Academic Graph API: `background`, `methodology` or `result`, possibly several, possibly none.
- **Reliance_Citation**: A `CITES` relationship whose Citation_Purpose includes `methodology` or `result`.
- **Purpose_Lookup**: The papers adapter step that reads Citation_Purpose and the citing sentences from the Semantic Scholar Academic Graph API.
- **Outlet_Registry**: The source profiles shipped inside the tracehound package under `tracehound/sources/news/`, each tested, used by a news run when the run names no sources.
- **Auto_Profile**: A source profile that tracehound builds itself for an outlet from the outlet's robots.txt, its `Sitemap:` lines, the feed links on its homepage and the standard news sitemap paths.
- **Trace_Command**: The `tracehound trace <url>` subcommand.

## Requirements

### Requirement 1: Court rulings

**User Story:** As a legal researcher, I want to trace a ruling upstream to the rulings it relies on and downstream to the rulings that cite it, so that I can see where a legal principle came from and how far it spread.

#### Acceptance Criteria

1. THE Courts_Adapter SHALL implement the adapter interface and register under the `tracehound.adapters` entry-point group.
2. WHEN a courts run is given a ruling as a seed, THE Courts_Adapter SHALL record the rulings it cites as upstream citations and the rulings that cite it as downstream citations.
3. WHERE the case-law index requires an Access_Token, THE Courts_Adapter SHALL read it from an environment variable named in the run configuration, and IF the token is missing, THEN THE CLI SHALL exit with USAGE naming the variable before any request is sent.

### Requirement 2: Blogs, newsletters and press releases

**User Story:** As a media researcher, I want blogs, newsletters and press offices as sources, so that I can see how much coverage repeats a press release or a post.

#### Acceptance Criteria

1. THE News_Adapter SHALL accept the Web_Publication_Kinds `blog`, `newsletter` and `press office` in source profiles, with the same discovery, fetch policy and completeness record as news sources.
2. WHEN a press office document is collected, THE Collection_Driver SHALL be able to treat it as a primary document that news documents cite.

### Requirement 3: Wikipedia references

**User Story:** As a reader, I want to see which sources a Wikipedia article relies on for a claim, so that I can follow the claim back to them.

#### Acceptance Criteria

1. THE Wikipedia_Adapter SHALL read an article and its references through Wikipedia's public API and record each reference as a citation.

### Requirement 5: A standard file format for any data

**User Story:** As a user with my own collection of dated documents that cite each other, I want to load it from plain files, so that tracehound traces it without anyone writing an adapter.

#### Acceptance Criteria

1. THE Files_Adapter SHALL read a folder named by `[adapter] folder` in the run configuration, holding `documents.jsonl` (one document per line) and optionally `sources.jsonl` (one source per line).
2. THE Files_Adapter SHALL require for each document a `url` or an `id`, a `title`, a `date` (YYYY-MM-DD) and a `source` key, and SHALL accept `summary`, `text`, `type`, `date_estimated`, `authors`, `cites`, `claims` and `tone`.
3. WHEN a document lists `cites`, THE Files_Adapter SHALL record each entry as a citation of kind `link`, `credit`, `first_credit` or `reference`, to a document by `url` or `id`, or to a source by `source` key.
4. WHERE documents carry `claims` (key and label) or `tone` (three rater scores from -2 to +2), THE claims and tone stages SHALL load them instead of asking a model, and SHALL record in `manifest.json` that the analysis was imported.
5. IF a line is not valid JSON, lacks a required field, or a file exceeds the collection size cap, THEN THE Files_Adapter SHALL record the line as unreadable with the reason and continue with the next line.
6. WHERE `[adapter] nouns` gives a singular and plural noun for documents and for sources, THE report SHALL use them; otherwise it SHALL use "document" and "source".
7. THE Files_Adapter SHALL send no network request.

### Requirement 6: Dates of Wikipedia articles

**User Story:** As a reader, I want an article dated by when it was first published, so that timelines and first-reporter figures mean the same as for other documents.

#### Acceptance Criteria

1. THE Wikipedia_Adapter SHALL date each article by its page-creation date, read from the article's `/wiki/<title>?action=info` page when robots.txt allows it.
2. IF the page-creation date cannot be read, THEN THE Wikipedia_Adapter SHALL keep the article undated, and THE report SHALL count it among undated documents.

### Requirement 7: Rate limits come from the service and the user

**User Story:** As a user, I want rate limits taken from the service's current terms and my own plan, so that no stale number decides how fast tracehound calls a service.

#### Acceptance Criteria

1. THE source profiles SHALL NOT state rate-limit numbers for an API; a profile MAY name the API's terms page in `[api] terms_url`.
2. THE agent skill SHALL tell the agent to read the terms page, state the limits and the time they imply to the user, and set `min_interval_seconds`, `max_per_hour` and `max_per_run` in the run's `[adapter]` table only as the user confirms.
3. WHERE no limits are set, THE Fetcher SHALL use the profile's polite default spacing and the bounded wait on 429 and 503 of the main spec's Requirement 7.4.

### Requirement 8: Related documents

**User Story:** As a reader, I want to see which documents are related to a document through the citations they share, with the shared items listed, so that I can find related work and check why it is related.

#### Acceptance Criteria

1. THE tracehound package SHALL provide a Saved_Query `shared_references` that returns, for the document id given in `$id`, one row per other counted document that cites at least one document or source the given document also cites, with the count of shared cited items and their ids, ordered by that count descending and then by document id.
2. THE tracehound package SHALL provide a Saved_Query `co_cited` that returns, for the document id given in `$id`, one row per other document cited together with the given document by at least one counted document, with the count of those citing documents and their ids, ordered by that count descending and then by document id.
3. WHEN the Report_Site is built, THE document panel of `index.html` SHALL show, under the headings "Cites the same sources" and "Cited together with", the first 5 rows of each Saved_Query for the selected document with each row's count and its shared items, taken only from those rows, and SHALL hide a list that has no rows.
4. FOR ALL Graphs, the counts and ids returned by `shared_references` and `co_cited` SHALL equal the same figures computed directly from the `CITES` relationships of the Graph.

### Requirement 9: Choosing papers by co-citation

**User Story:** As a researcher, I want a papers run to collect the references and citing papers most closely tied to the seed, not only the most cited ones, so that recent and specific work is not crowded out by old and famous work.

#### Acceptance Criteria

1. WHERE `[adapter] rank` is `cocitation` (the default), THE papers adapter SHALL order each work's reference candidates by the sum of: the number of roots whose reference lists hold the candidate, the number of references the candidate shares with the roots, and the number of works OpenAlex reports as citing both the candidate and a root; and SHALL order citing candidates by the sum of: the number of roots the candidate cites, the number of references it shares with the roots, and the number of works citing both it and a root multiplied by the recency weight `1 + ln(1 + 4 / t)`, where `t` is the years since publication with a minimum of 1.
2. WHERE `[adapter] rank` is `cited_by`, THE papers adapter SHALL order candidates by OpenAlex `cited_by_count`, as before.
3. THE papers adapter SHALL break ties by `cited_by_count` descending and then by OpenAlex work id, so that the same responses always give the same order.
4. THE papers adapter SHALL send at most `[adapter] max_rank_queries` co-citation count requests per run (default 200), SHALL score candidates without the co-citation term once that cap is reached, and SHALL record in the method report how many candidates were scored without it.
5. IF `[adapter] rank` holds a value other than `cocitation` or `cited_by`, or `max_rank_queries` is not a whole number of at least 0, THEN THE Run_Configuration SHALL reject the file with USAGE naming the field.

### Requirement 10: Citation purpose for papers

**User Story:** As a researcher, I want to know whether a paper relies on a reference for its method or results or only mentions it as background, so that reach and upstream counts reflect reliance and not every passing mention.

#### Acceptance Criteria

1. WHERE `[adapter] citation_purpose` is true (the default), THE Purpose_Lookup SHALL, for each collected paper with a DOI or arXiv id, read its references from the Semantic Scholar Academic Graph API through the shared fetcher, under the source profile `sources/semanticscholar.toml`, sending the key from the environment variable named in that profile only when it is set.
2. WHEN a Semantic Scholar reference matches a `CITES` relationship of that paper by DOI or arXiv id, compared without regard to case, THE Purpose_Lookup SHALL store on that relationship `purpose` (the sorted list of intents), `influential`, at most 3 citing sentences each cut to 300 characters, and `purpose_from = "semantic_scholar"`.
3. IF a paper has no DOI or arXiv id, the API returns an error or no reference matches, THEN THE Purpose_Lookup SHALL leave `purpose` unset on those relationships, count them as purpose unknown, and continue with the next paper.
4. THE tracehound package SHALL provide Saved_Queries `reliance_upstream` and `reliance_reach` that follow only Reliance_Citations, and THE Report_Site SHALL show, next to each upstream and reach figure of a papers run with purpose data, the same figure over Reliance_Citations and the count of citations with purpose unknown.
5. WHEN the Exporter writes the limits block of a papers run, THE Exporter SHALL record the count of reference citations with a purpose, with purpose unknown, and the base they are taken of.
6. THE Purpose_Lookup SHALL treat citing sentences as quoted data from published papers, insert them into report pages through `textContent` only, and pass them to no model.
### Requirement 11: Trace from one link

**User Story:** As a user, I want to give tracehound one article link and have it find where the story came from and who carried it, so that I do not have to choose outlets or write configuration first.

#### Acceptance Criteria

1. WHEN `tracehound trace <url>` is invoked, THE Trace_Command SHALL read the page at `<url>` through the shared fetcher, create a run named from the page's domain and date unless `--name` is given, use the page's headline as the topic and the subject from `--subject` or, when it is not given, from the headline, set the Window from 7 days before the page's date to the day of the call unless `--start` or `--end` is given, make the page the run's seed, and run every Stage as `tracehound run` does.
2. WHERE a news run's configuration names no sources, THE Run_Configuration SHALL use every profile of the Outlet_Registry, together with an Auto_Profile for the seed's outlet when the seed's domain belongs to no registry profile.
3. WHEN the citations of collected documents link to an outlet's domain that belongs to no profile of the run, THE news adapter SHALL build an Auto_Profile for that outlet, add it to the run's sources for discovery in the same generation, and record it in the run folder under `sources/`, except that a domain ending in `.gov`, `.mil` or `.gov.<country code>`, a subdomain starting with `ir.` or `investor.` or `investors.`, or a domain listed in `primary.domains` SHALL be treated as a primary source: its linked pages are recorded as Primary_Documents and no listing of it is read.
4. WHEN THE news adapter builds an Auto_Profile, IT SHALL read the outlet's robots.txt, take the `Sitemap:` lines it lists, the RSS and Atom feed links of the homepage and the paths `/news-sitemap.xml` and `/sitemap_news.xml` where robots.txt allows them, and record the outlet's display name from the homepage's site name, its domain and the methods found.
5. IF an outlet's robots.txt disallows the homepage, the outlet states that its content may not be used for AI or machine learning in a `robots.txt` comment or an `ai.txt` or `tdmrep.json` file, or no listing is found, THEN THE news adapter SHALL record the outlet as missing with that reason in the Completeness_Record and SHALL fetch nothing else from it.
6. THE Outlet_Registry SHALL hold at least 20 profiles, each passing `tracehound sources --check`, and THE Completeness_Record SHALL state that outlets neither in the Outlet_Registry nor linked from collected documents are not searched.
7. IF the page at `<url>` cannot be read or has no date, THEN THE Trace_Command SHALL exit with USAGE naming the reason, unless `--start` is given, in which case an undated seed is accepted.
8. THE Trace_Command SHALL accept `--keyword` (repeatable), written to `relevance.keywords_any`, and `--prefilter` / `--no-prefilter`, written to `relevance.listing_prefilter` (default on), and SHALL print in its `--json` result how many listed entries the headline prefilter skipped per source.
### Requirement 12: Merging claims that state the same thing

**User Story:** As a reader, I want one claim for one statement, even when outlets word it differently, so that the claim timeline shows the whole spread of what was said instead of several thin fragments.

#### Acceptance Criteria

1. WHEN the claims stage has named every group of a generation and the run has at least two claims, THE claims stage SHALL write one merge request holding every claim key with its label and its count of carrying documents, and SHALL exit with AWAITING_MODEL until the request has an answer.
2. THE merge prompt SHALL ask the model to list sets of claims that state the same thing about the subject, each set with the key of the claim whose label is kept, and SHALL tell the model to leave apart claims that differ in who said it, what was said, a number or a date.
3. WHEN the merge answer is valid, THE claims stage SHALL move every CARRIES relationship of a merged claim to the kept claim, keeping one CARRIES per document and claim with the union of sentence indexes, SHALL delete the merged Claim nodes, and SHALL record each merge in the run folder with the keys and labels involved.
4. IF the merge answer is not valid JSON, names an unknown key, or puts a key in two sets, THEN THE claims stage SHALL ask once more and, on a second failure, leave the claims unmerged and record the failure in the limits block.
5. WHERE `[claims] merge` is false, THE claims stage SHALL send no merge request.
### Requirement 4: Further domains

**User Story:** As a maintainer, I want a list of further domains to assess, so that each can be specified when its data access is settled.

#### Acceptance Criteria

1. THE spec SHALL list as later candidates: laws and legislation, patents, and fact checks published as ClaimReview data, each to be specified only after its access terms and any Access_Token requirement are confirmed.