---
name: openalex-api
description: Reference for the OpenAlex scholarly API as used by tracehound's papers adapter - works records, filters for citing and referenced works, abstracts, paging limits and the no-key usage budget. Use when writing or debugging the papers adapter or its tests.
---

# OpenAlex for the papers adapter

OpenAlex is a free, open index of scholarly works with reference lists. tracehound uses it without a key. Confirm details against the current documentation at https://help.openalex.org/ before relying on a limit; the figures below are the ones the design was built on.

## Why OpenAlex

- Each work record carries its **reference list** as OpenAlex ids (`referenced_works`), and works that cite a given work can be listed with a filter. That is what the citation graph needs.
- arXiv's API returns metadata and abstracts but no reference lists.
- No key is needed for the request rates tracehound uses.

## Records

- A work has an id like `https://openalex.org/W2741809807`; tracehound stores the short form `W2741809807` as an external id.
- Useful fields: `id`, `doi`, `title`, `publication_date`, `authorships` (authors and institutions), `referenced_works`, `abstract_inverted_index`.
- **Abstracts come as an inverted index:** a map from each word to the list of positions where it appears. Rebuild the text by placing each word at each of its positions and joining in position order. A missing or empty index means no abstract; keep the work with partial text.

## Queries

- One work: `GET https://api.openalex.org/works/W…` or `/works/doi:10.…`
- Works citing a work: `GET /works?filter=cites:W…`
- Search titles and abstracts: `GET /works?search=…` combined with `filter=from_publication_date:YYYY-MM-DD,to_publication_date:YYYY-MM-DD`
- Several works by id in one call: `GET /works?filter=openalex_id:W1|W2|…` (batch up to 100 ids)
- Ask only for needed fields with `select=` to keep responses small.

## Paging and limits

- Basic paging uses `page` and `per_page` (at most 100 per page) and reaches at most the first 10,000 results of a query. Deeper results need cursor paging, which the adapter does not use without a key.
- Without a key there is a daily request budget. When a response says the budget is used up, the adapter stops discovery for the run, records the gap in the completeness record with outcome `budget`, and leaves the rest for a later `update`.
- Send requests through tracehound's shared fetcher so rate limits, caching and size caps apply. Send no key, token or email address.

## Tests

Use recorded or synthetic JSON fixtures under `tests/fixtures/openalex/`. Tests never call the live API.
