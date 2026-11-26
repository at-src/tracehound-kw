# Requirements Document

## Introduction

tracehound traces claims through dated documents that cite each other. Version 1 ships two adapters: news and papers. This spec collects further adapters for other kinds of dated, citing documents. Each adapter plugs into the existing adapter interface in `adapters/base.py`, so the core (graph store, citations, tracing, reach, PageRank, report) stays unchanged.

This document is an outline. Each adapter will be specified in detail, with its design and tasks, before it is built. It is built after the papers adapter.

## Glossary

- **Adapter**: A domain module implementing the adapter interface in `adapters/base.py`.
- **Courts_Adapter**: An adapter for court rulings and legal opinions, reading a public case-law index.
- **Web_Publication_Kinds**: Source kinds for blogs, newsletters and press offices, read with the news adapter's listing readers.
- **Wikipedia_Adapter**: An adapter for Wikipedia articles and the references they cite.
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

### Requirement 4: Further domains

**User Story:** As a maintainer, I want a list of further domains to assess, so that each can be specified when its data access is settled.

#### Acceptance Criteria

1. THE spec SHALL list as later candidates: laws and legislation, patents, and fact checks published as ClaimReview data, each to be specified only after its access terms and any Access_Token requirement are confirmed.