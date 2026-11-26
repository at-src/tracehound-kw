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
│   ├── runs.py             # run folder state: manifest.json and the shared stage runner (generations, snapshots)
│   ├── graph/
│   │   ├── interface.py    # the store interface every backend implements
│   │   ├── relate_store.py # Relate implementation
│   │   └── queries/        # one .cypher file per query, loaded by name
│   │       └── schema/     # constraints and indexes, applied in file order
│   ├── collect/            # discovery, fetching, extraction, dedup
│   │   └── records.py      # shared collection records
│   ├── analyse/            # registry.py, citations, resolve, claims, tone, language rules, stats
│   │   └── lexicons/       # core word lists (.toml)
│   ├── model/              # model providers: agent batch files, HTTP, fake
│   │   └── prompts/        # prompt templates (.txt)
│   ├── adapters/
│   │   ├── base.py         # adapter interface and registry: entry-point loading, get_adapter, rejected adapters, `adapters` subcommand
│   │   ├── news.py         # news adapter
│   │   ├── papers.py       # papers adapter (OpenAlex)
│   │   └── lexicons/       # adapter word lists (.toml)
│   ├── report/
│   │   ├── export.py       # graph → report JSON
│   │   ├── diff.py         # changes between generations of a run
│   │   └── site/           # static report template
│   └── skill/              # agent skill files shipped in the package
├── sources/                # one profile file per source (default profiles folder; `--sources-dir` names another)
├── examples/               # finished example reports with their .rl graphs
├── tests/
│   ├── conftest.py         # blocks sockets to any host other than 127.0.0.1
│   ├── unit/               # mirrors the package layout
│   ├── properties/         # Hypothesis property tests
│   ├── fakes/              # fake adapter, fetcher and model provider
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
