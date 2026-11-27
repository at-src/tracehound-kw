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

### Requirement 4: Further domains

**User Story:** As a maintainer, I want a list of further domains to assess, so that each can be specified when its data access is settled.

#### Acceptance Criteria

1. THE spec SHALL list as later candidates: laws and legislation, patents, and fact checks published as ClaimReview data, each to be specified only after its access terms and any Access_Token requirement are confirmed.