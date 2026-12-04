---
inclusion: always
---

# Structure

Planned layout. Keep this file in step with the real tree.

```
tracehound/
├── src/tracehound/
│   ├── cli.py              # entry point and subcommands
│   ├── errors.py           # exit codes, exception types, exception → exit code mapping
│   ├── config.py           # run configuration: topic, window, sources (include and profiles folder)
│   ├── profiles.py         # source profile loader and checks (shared, adapter, sources.include), `sources` subcommand
│   ├── runs.py             # run folder state (manifest.json), the stage runner, and the init, status, query and run subcommands
│   ├── seedtrace.py        # `trace <url>`: a news run started from one link (seed page, derived name, topic and window)
│   ├── sources/
│   │   └── news/           # the outlet registry: news profiles shipped with the package, used when sources.include is empty
│   ├── graph/
│   │   ├── interface.py    # the store interface every backend implements
│   │   ├── relate_store.py # Relate implementation
│   │   └── queries/        # one .cypher file per query, loaded by name
│   │       └── schema/     # constraints and indexes, applied in file order
│   ├── collect/            # discovery, fetching, extraction, dedup
│   │   ├── fetch.py        # polite fetcher: robots.txt, rate limits, caps, access markers, disk cache
│   │   ├── records.py      # shared collection records
│   │   ├── rows.py         # document and source rows for the graph
│   │   ├── run.py          # collection driver and the `collect` subcommand
│   │   ├── dedup.py        # URL canonicalisation and copy collapse
│   │   ├── relevance.py    # relevance filter: subject mentions
│   │   ├── completeness.py # per-source completeness records
│   │   ├── excerpts.py     # trim_words: word trimming for summaries shown on report pages
│   │   ├── primary.py      # primary documents (filings, statements, datasets) cited by coverage
│   │   ├── link_list.py    # recall against a link list
│   │   ├── listings.py     # news sitemaps, sitemap indexes, RSS, HTML listings, site search
│   │   ├── extract_html.py # article text and metadata through trafilatura
│   │   ├── autoprofile.py  # automatic news profiles for linked and seed outlets (robots.txt, homepage feeds, AI reservations)
│   │   └── wayback.py      # opt-in archive fallback (Wayback CDX and availability API)
│   ├── analyse/            # registry.py, citations, resolve, claims, tone, language rules, stats
│   │   ├── sentences.py    # rule-based sentence splitting
│   │   ├── citations.py    # citation core: source-name matcher, link and credit resolution, one edge per target
│   │   ├── cite_stage.py   # the `cite` subcommand: CITES edges, cited sources and primary documents
│   │   ├── trace.py        # the `trace` subcommand: upstream, downstream, reach and shortest path of one document
│   │   ├── rank.py         # the `rank` subcommand: PageRank in the graph, sensitivity variants, rank agreement
│   │   ├── tone.py         # the `tone` subcommand: batches, three raters, response checks and retry, median and agreement
│   │   ├── embed.py        # local hashed sentence embeddings for grouping claim sentences
│   │   ├── claims.py       # the `claims` subcommand: subject sentences, local grouping, model naming, Claim and CARRIES
│   │   ├── resolve.py      # the `resolve` subcommand: source credits resolved to documents through shared claims, then later statements
│   │   ├── search.py       # the `search` subcommand: full-text search over documents and full text, vector search over subject sentences
│   │   ├── stats.py        # coverage statistics: wrappers over first reporter, framing, tone, language, timeline, source table, event split and region queries
│   │   ├── statements.py   # later statements: Statement nodes and MENTIONS (link or phrase), found without a model
│   │   ├── language.py     # the `language` subcommand: claim framing, loaded words and unnamed sources from the lexicons
│   │   ├── review.py       # `language --sample` and `--review`: review samples, precision and estimated recall
│   │   └── lexicons/       # core word lists (.toml): attribution, hedges, denial, label_patterns, loaded_words, unnamed_sources
│   ├── model/              # model providers: agent batch files, HTTP, fake
│   │   ├── provider.py     # requests and responses, agent handoff, HTTP and fake providers, plan and approval
│   │   ├── log.py          # call log: prompt, input, response, parsed result and usage per request
│   │   ├── delimit.py      # quoted-data delimiting and prompt loading
│   │   └── prompts/        # prompt templates (.txt): tone.system.txt, claims.system.txt
│   ├── adapters/
│   │   ├── base.py         # adapter interface and registry: entry-point loading, get_adapter, rejected adapters, `adapters` subcommand
│   │   ├── news.py         # news adapter
│   │   ├── news_seeds.py   # news seed URLs and the upstream walk
│   │   ├── papers.py       # papers adapter (OpenAlex)
│   │   └── lexicons/       # adapter word lists (.toml): news_attribution, news_sources
│   ├── report/
│   │   ├── export.py       # the `export` subcommand: sections, limits and run block → report.json, graph.json, excerpt copies
│   │   ├── findings.py     # headline findings chosen by rules, figure wording and rule-file checks
│   │   ├── findings.toml   # shipped finding rules
│   │   ├── layout.py       # citation graph view: seeded force layout, edge widths, legend → report.json graph_view
│   │   ├── diff.py         # changes between generations of a run
│   │   ├── explorer.py     # explorer-queries.json (schema, loading statements, saved queries) and graph.json loading into a store
│   │   ├── wasm.py         # Relate WASM licence check and bundling into site/vendor/relate/ (`python -m tracehound.report.wasm <package dir>`)
│   │   ├── serve.py        # the `serve` subcommand: the report folder over HTTP on 127.0.0.1
│   │   ├── build.py        # the `report` subcommand: site copy, data.js (report data and filled section wording) and reader pages articles/<id>.html
│   │   └── site/           # static report template; text.json holds report wording templates; index.html, style.css and app.js build the report sections; documents.js the filterable document list; graph.js draws the source and document views; explorer.html, explorer.js and worker.js run live Cypher on Relate's WASM build; vendor/relate/ holds the bundled engine files when they pass the licence check
│   └── skill/              # agent skill files shipped in the package
├── sources/                # one profile file per source (default profiles folder; `--sources-dir` names another)
├── examples/               # finished example reports with their .rl graphs
├── power/                  # the agent workflow packaged as a Kiro Power
├── tests/
│   ├── conftest.py         # blocks sockets to any host other than 127.0.0.1
│   ├── unit/               # mirrors the package layout
│   ├── properties/         # Hypothesis property tests
│   ├── integration/        # end-to-end runs over local HTTP servers, marked `integration`
│   ├── fakes/              # fake adapter, fetcher and model provider
│   │   ├── transport.py    # fake transport and clock for fetcher tests
│   │   └── wayback.py      # fake transport for a synthetic site and the Wayback endpoints
│   └── fixtures/           # small synthetic fixtures
├── docs/
│   └── reviews/            # review reports written after each part
├── scratch/                # throwaway work, gitignored
├── runs/                   # run output, gitignored
├── .kiro/
│   ├── steering/           # standing rules
│   ├── specs/              # the tracehound spec
│   ├── agents/             # reviewer, source-builder, neutrality-checker
│   ├── skills/             # relate-cypher, openalex-api, add-a-source
│   └── hooks/              # hook definitions; scripts/ holds their helpers
├── pyproject.toml
├── README.md
├── CONTRIBUTING.md
└── LICENSE
```

## Conventions

- **Modules depend on `graph/interface.py`, never on `relate_store.py`.**
- **The core imports only `adapters/base.py`** from `adapters/`, never `news.py` or `papers.py`.
- **Queries** live in `src/tracehound/graph/queries/`, one per file, named after what they return (`first_reporter.cypher`, `reach.cypher`). No Cypher strings in Python code.
- **Source profiles** are self-contained files in `sources/`, one per outlet or site. Adding a source needs no code changes elsewhere.
- **Run output** goes to `runs/<run-name>/`: the `.rl` graph, cached pages, model inputs and outputs, and the report. Finished examples are copied into `examples/`.
- **Tests** mirror the package under `tests/unit/`; property tests live in `tests/properties/`.
- **Names:** modules and functions in `snake_case`, classes in `PascalCase`, CLI subcommands as single lowercase words.
