# tracehound

tracehound is for finding where a claim came from. Give it one link to a news story, a research paper or a court ruling, and it walks upstream to the source the claim started from and downstream to everyone who repeated it: who carried it first, who credited whom, how far it spread, and how each document worded it.

It's for anyone whose work starts with "where did this come from?": journalists and editors checking a story before they repeat it, fact-checkers and OSINT researchers following a statement from a post or a press release through the coverage, researchers tracing which earlier work a paper relied on and who built on it, legal researchers following a ruling through the cases it cites and the ones that cite it, and readers who want to see the trail behind what they read.

A claim in forty outlets can rest on one report. A paper can build on a result that was only mentioned in passing. Following that trail by hand means opening every document, every link and every "according to". tracehound does it in one run, writes everything to one Relate graph file, and builds a report that opens offline. Every number in the report comes from a saved query over that graph, so the same graph always gives the same answer. tracehound measures: it does not call coverage a campaign or a claim false, and it does not decide who is right.

It runs from the command line or through the user's own coding agent, packaged as a Kiro Power in [`power/`](power/). The agent runs the commands and answers the few model steps with its own model, so there is no API key and no account.

| | |
|---|---|
| ![The claim timeline: one claim followed through 824 stories, with the selected story ringed, the stories it cites above and the stories that cite it below](docs/images/claim-timeline.png) | ![The source network of the Trump Accounts run: outlets that cite many sources, sources outside the run, and outlets that neither cite nor are cited](docs/images/source-network.png) |
| A claim followed through 824 stories from 40 outlets. | The source network of a live news run, from one Yahoo Finance link. |
| ![The ReAct paper traced from itself: the papers it relied on and the papers that built on it](docs/images/arxiv-react.png) | ![A spread tree that starts at irs.gov and fans out to the stories that link to it](docs/images/spread-tree.png) |
| The ReAct paper on arXiv: what it relied on, who built on it, and for what. | A claim traced from the official page its stories link to. |

## What it answers

| Question | Where the report shows it |
|---|---|
| Where did this claim come from? | The spread tree, from the credited origin or the source the stories link to |
| Who reported it first, and who the same day? | The claim timeline and its seed story |
| How far did it spread? | Direct and total reach of each document |
| Which sources does the coverage lean on? | The source network and PageRank, with "cited by" beside every score |
| Did a paper rely on this work, or only mention it? | Reach and upstream counted through method and result citations |
| How was it covered? | Tone with rater agreement, stated as fact or attributed, loaded words, unnamed sources |
| What could not be read? | The limits section, per source, with the reason |
## The model

Every domain is the same shape:

```mermaid
flowchart LR
    S[Sources<br/>outlets, authors, courts] -->|publish| D[Documents<br/>stories, papers, rulings]
    D -->|cite| D
    D -->|carry| C[Claims<br/>what was said]
```

| Domain | Source | Document | Citation | Adapter |
|---|---|---|---|---|
| News | Outlet | Story | Link, or "according to X" | `news` |
| Research | Author | Paper | Reference list, with citation purpose | `papers` (OpenAlex, Semantic Scholar) |
| Law | Court | Ruling | Cited opinion | `courts` (CourtListener) |
| Wikipedia | Wiki | Article | Reference | `wiki` |
| Anything else | Any | Any dated record | Any link | `files` (JSON Lines) |

Each run is one [Relate](https://relatedb.ai) graph file, `runs/<run>/<run>.rl`. Relate is an embedded graph database queried with Cypher. tracehound keeps every query as a file in `src/tracehound/graph/queries/` (112 of them), and the report is exported only from their results.

## How it works

```mermaid
flowchart LR
    L[One link] --> T[trace]
    T --> CO[collect<br/>sitemaps, feeds, APIs]
    CO --> CI[cite<br/>links, credits, references]
    CI --> CL[claims<br/>sentence groups, named by the agent]
    CL --> RE[resolve<br/>credit to the earliest document]
    RE --> TO[tone<br/>three raters on headlines]
    TO --> LA[language<br/>fact or attributed, loaded words]
    LA --> RA[rank<br/>PageRank in Cypher]
    RA --> EX[export<br/>report.json, graph.json]
    EX --> RP[report<br/>static site]
```

| Stage | What it does |
|---|---|
| `collect` | Reads each source's own news sitemaps, sitemaps, feeds and archive pages, or a public API. Follows robots.txt and AI-use opt-outs, rate-limits per host, and records every page it could not read and why. Removes wire copies and duplicates. |
| `cite` | Finds citations without a model: links inside the article body, and attribution phrases such as "according to" matched against source names. App, share, shortener and search links are dropped. For papers, it reads reference lists and asks Semantic Scholar why each reference is cited: background, methodology or result. |
| `claims` | Groups the sentences that mention the subject with local hashed embeddings in Relate's vector index (no model, no network), and asks the agent's model to name each group. A second short request merges groups that state the same thing. |
| `resolve` | Turns "according to Outlet X" into a citation of Outlet X's earliest story that carries the same claim. |
| `tone` | Three independent raters score each headline and summary from −2 to +2. The median and the raters' agreement are published. |
| `language` | Rules, checked against hand labels, find whether a claim is stated as fact or attributed, loaded words and unnamed sources. |
| `rank` | PageRank over the citation graph, computed with iterative Cypher updates and checked against networkx in the tests, with sensitivity variants. |
| `export`, `report` | `report.json` and `graph.json`, then a static site that opens from disk with no build step and works offline. |

The model only ever sees short text: headlines, summaries and sentences that mention the subject. Every request and answer is saved in the run folder.

### Trace from one link

```sh
tracehound trace "https://finance.yahoo.com/.../elon-musk-is-giving-kids-spacex-shares..." --subject "Trump Accounts"
```

tracehound reads the page, takes the topic from its headline, sets the window from a week before the article to today, and searches its 25 bundled outlets. For the seed's outlet, and every outlet the coverage links to, it builds a source profile on the spot from robots.txt, sitemap lines and feed links. Government and investor-relations sites are kept as primary documents and never crawled. Seventeen outlets that block reading or reserve AI use are listed in `src/tracehound/sources/news/REFUSED.md` with the reason. When the claims and tone steps need a model, the run stops and waits for the user's own agent to answer.

### The report

- **Follow a claim**: the claims, most carried first, each with a day-by-day timeline. Pick a story and the timeline reorders around it: what it cites above, the story ringed, what cites it below.
- **Spread tree**: the claim from its credited origin, or from the outside source its stories link to, level by level.
- **The source network**: who cites whom, sized by PageRank, with sources outside the run and unconnected outlets shown as they are.
- **Related documents**: for each document, the documents that cite the same sources and the documents cited together with it.
- **Method or results**: for papers, how much of a paper's reach comes through citations for its method or results.
- **Every figure with its base**: "12 of 40 stories", never a bare percentage. Each report has a limits section: what could not be read, partial text, estimated dates and how far the raters agreed.
- **Cypher explorer**: live Cypher over the run's graph in the browser, using Relate's WebAssembly build (`tracehound serve`).

Every page works on a phone and in dark mode.

## The code

### The graph (`src/tracehound/graph/`)

- `interface.py`: the store interface, the only way any module touches the database. Callers name a query; they never pass Cypher text.
- `relate_store.py`: the Relate implementation and the only module that imports `relate`. Writes go in batches of 500 rows, each in its own transaction.
- `queries/`: 112 saved queries, one `.cypher` file each, with a header naming what it returns, its parameters and whether it reads or writes. Reach and upstream use quantified path patterns (`-[:CITES]->{1,6}`), shortest paths use `SHORTEST`, related documents and co-citation are single pattern matches, and PageRank runs as iterative `SET` updates.

### Collection (`src/tracehound/collect/`)

- `fetch.py`: the polite fetcher. One honest user agent, robots.txt, per-host rate limits, back-off on 429 and 503 bounded by the user's `max_wait_seconds`, size and redirect caps, and a disk cache per run. A response cut off mid-body is a failed read, not a crash.
- `listings.py`: readers for news sitemaps, sitemap indexes, RSS and Atom feeds and HTML listing pages.
- `autoprofile.py`: builds a source profile for an unknown outlet from robots.txt, `Sitemap:` lines, feed links and the standard news sitemap paths. It refuses an outlet whose robots.txt disallows the homepage or that reserves AI use in a robots.txt comment, `ai.txt` or `tdmrep.json`.
- `extract_html.py`: trafilatura for text, links and metadata; only links inside the article body are kept.
- `dedup.py`, `relevance.py`: canonical URLs, wire copies and re-posts collapsed into one document; word-bounded subject mentions, aliases and keywords.
- `primary.py`: filings, statements and official pages that coverage cites, kept as primary documents and never crawled.
- `completeness.py`: the per-source record of what was listed, read in full, read in part, skipped and why.
- `wayback.py`: the opt-in archive fallback, for pages that robots.txt allows but that could not be read directly.

### Adapters (`src/tracehound/adapters/`)

Everything domain-specific sits behind `base.py`: discovery, extraction, citations, document types and which analyses apply. The core never imports an adapter. Adapters register under the `tracehound.adapters` entry-point group.

- `news.py`, `news_seeds.py`: outlets and their own listings; links and "according to" credits; the seed's upstream walk.
- `papers.py`: OpenAlex works and reference lists; co-citation ranking with a recency weight; citation purpose from Semantic Scholar.
- `courts.py`: CourtListener opinions and the opinions they cite, with the user's token.
- `wiki.py`: Wikipedia articles, dated by page creation, and their references.
- `files.py`: any dated documents that cite each other, from `documents.jsonl` and `sources.jsonl`, with optional imported claims and tone.

### Analysis (`src/tracehound/analyse/`)

- `citations.py`, `cite_stage.py`: citations into `CITES` relationships, one per citing document, target and kind, with a flag when the cited document is dated later.
- `claims.py`, `embed.py`: sentence grouping with BLAKE2b-hashed word and bigram vectors, the naming requests, and the merge request for claims that state the same thing.
- `resolve.py`: a credit becomes a citation of the credited source's earliest document carrying the same claim, dated no later than the citing one.
- `tone.py`: three raters per batch, items shuffled per rater, median and exact and within-one agreement.
- `language.py`, `review.py`: framing and loaded-word rules from short shipped word lists, and their scoring against hand labels.
- `rank.py`: PageRank by Cypher iteration, four variants (damping 0.85, 0.5, 0.95 and unweighted) compared by Spearman rank correlation.
- `trace.py`, `search.py`: one document's upstream, downstream, reach and shortest path; full-text and vector search through Relate's indexes.

### Model steps (`src/tracehound/model/`)

- `provider.py`: three providers. `agent` writes each request as `prompt.txt` and `input.json` and exits with code 3 until the user's agent writes `response.txt`; an OpenAI-compatible HTTP provider for direct use, only after the user approves the planned calls; and a fake for tests.
- `delimit.py`: fetched text is wrapped once in quoted-data markers before it enters a prompt.
- `log.py`: every call's prompt, input, raw answer, parsed result and usage, kept in the run folder.

### The report (`src/tracehound/report/`)

- `export.py`, `findings.py`: `report.json` and `graph.json` from saved queries only, byte-identical for the same graph, with the graph file's SHA-256; headline findings chosen by rules, each stating its base.
- `site_data.py`, `layout.py`: the interactive page's data; a seeded force layout for the source network.
- `build.py`, `site/`: the static site in plain HTML, CSS and JavaScript, with text inserted only through `textContent`.
- `explorer.py`, `wasm.py`, `serve.py`: the browser Cypher explorer on Relate's WebAssembly build, and a local server for it.
- `diff.py`: what changed between generations.

### Runs (`src/tracehound/`)

- `cli.py`: every subcommand, `--json` output and fixed exit codes.
- `runs.py`, `update.py`: generations and snapshots; `update` collects only what is new.
- `seedtrace.py`: `trace <url>`.
- `compare.py`: runs side by side, with figures marked when their rubrics differ.
## Examples

Each folder in `examples/` holds the run's `.rl` graph, its configuration and the finished report. Open `report/index.html`.

| Example | Adapter | What it traces |
|---|---|---|
| `musk-trump-accounts-full` | `news` | From one Yahoo Finance link: 100 stories from 16 outlets on SpaceX and Musk pledging shares to children's Trump Accounts, collected live in two generations. |
| `jensen-coverage` | `files` | 1,641 stories from 40 outlets on one story, imported as JSON Lines with headlines only. One claim reaches 824 stories. |
| `react-papers` | `papers` | The ReAct paper (arXiv 2210.03629): 63 papers, its references and the citing papers most closely tied to it by co-citation, with citation purpose. |
| `transformer-papers` | `papers` | "Attention Is All You Need" and its neighbourhood. |
| `loper-bright-rulings` | `courts` | Loper Bright v. Raimondo and the rulings it cites and that cite it. |
| `transformer-wiki` | `wiki` | Wikipedia's Transformer articles and their references. |

## Setup

Requirements: Python 3.11 or later.

```sh
git clone <this repository>
cd <the cloned folder>
python -m venv .venv
.venv/bin/pip install -e .[test]        # Windows: .venv\Scripts\pip install -e .[test]
```

Trace a story:

```sh
tracehound trace "<article url>" --subject "<how headlines name it>" --json
# the run stops at the claims step; answer the requests (see the agent below), then
tracehound run <run> --json
tracehound serve <run>                  # or open runs/<run>/report/index.html
```

Trace a paper:

```sh
# examples/react-papers/run.toml holds the seed: [adapter] seeds = ["arxiv:2210.03629"]
tracehound init react-papers --from-config examples/react-papers/run.toml --json
tracehound run react-papers --json
```

The test suite needs no network:

```sh
.venv/bin/python -m pytest -q
```

## With your own agent

tracehound is built to be driven by the user's coding agent. The agent runs the commands, answers the model requests with its own model, and reads the graph. No API key and no account are needed.

- **Kiro Power**: [`power/`](power/) packages the workflow: `plugin.json`, the instructions in `dev.kiro/INSTRUCTIONS.md`, and steering for answering model requests, querying graphs and describing results neutrally.
- **Agent skill**: `tracehound skill --install` copies the same instructions into a project for agents that read skill folders.
- **MCP**: Relate's own MCP server serves a run's graph read-only, so an agent can explore it with Cypher. It offers `read_cypher` and `get_schema`, and refuses writes.

```json
{
  "mcpServers": {
    "tracehound-run": {
      "command": "relate",
      "args": ["serve", "--mcp", "stdio", "--database", "/ABSOLUTE/PATH/runs/RUN/RUN.rl", "--read-only"]
    }
  }
}
```

Every CLI command takes `--json`, prints one JSON object and exits with a fixed code: 0 ok, 3 waiting for the agent's model answers, 4 partial, 5 graph locked, among others. The CLI never prompts.

## Commands

| Command | What it does |
|---|---|
| `trace <url>` | Start a news trace from one story. `trace <run> --id <doc>` shows a document's upstream, downstream and reach. |
| `init <run>` | Create a run folder, its configuration and its graph. |
| `run <run>` | Run every stage in order, skipping finished ones. |
| `collect`, `cite`, `claims`, `resolve`, `tone`, `language`, `rank`, `export`, `report` | Run one stage. |
| `update <run>` | Add a generation: collect what is new and rerun later stages for it. |
| `diff <run>` | What changed since the previous generation. |
| `compare <runs...>` | Put finished runs side by side, marking figures that are not comparable. |
| `query <run> <name>` | Run one saved query and print its rows. |
| `search <run> <text>` | Find documents and subject sentences by full text or meaning. |
| `status <run>` | Generation, stage status, node counts and pending model requests. |
| `serve <run>` | Serve the report on 127.0.0.1, with the Cypher explorer. |
| `sources [--check]` | List source profiles, or check them. |
| `adapters` | List registered adapters. |
| `skill [--install]` | Print or install the agent skill. |

## Testing

- **Property-based tests** (`tests/properties/`, Hypothesis): one test per correctness property in the designs, 67 properties in all. The full run, with every property at its full example count, passes: 222 tests. Examples: exporting the same graph twice gives byte-identical files; PageRank in Cypher matches networkx; a related-document count equals the count computed from the raw citations; an automatic source profile is built only when robots.txt allows it and no AI-use reservation is declared.
- **Unit tests** (`tests/unit/`), mirroring the package: 1,247 tests in the default run.
- **Integration tests** (`-m integration`): the whole pipeline from `init` to `report`, then `update` and `diff`, on a fake adapter and fake model.
- **Example tests**: each example's report records the SHA-256 of its graph file, and the test checks it matches.

## Built with Kiro

tracehound was built with Kiro CLI, spec first. Everything Kiro used is in [`.kiro/`](.kiro/).

### Specs

Two specs, each with requirements, a design with correctness properties, and a task list:

- `.kiro/specs/tracehound`: the core. Graph store, collection, citations, claims, tone, language rules, PageRank, export, report, incremental runs, the papers adapter, the agent skill and the examples. 50 requirements, 57 correctness properties, 168 tasks, all complete.
- `.kiro/specs/more-adapters`: courts, Wikipedia, the files adapter, user-set rate limits, related documents, co-citation ranking, citation purpose, tracing from one link, claim merging, and a final task that runs every property test at its full example count. 12 requirements, 10 correctness properties, 49 tasks, all complete.

Each task names the requirements it meets and is ticked in the commit that implements it, so the history shows when each part of the spec landed.

### The spec grew from real runs

The design was tested against live data, and every gap it found went back into the spec before the code changed:

| Found in a live run | Spec change |
|---|---|
| Export ran out of memory on a dense citation graph. | Reach counted along one shortest path per document. |
| The ReAct report did not open on ReAct. | Seed documents come first and trace from themselves. |
| A news trace needed outlets chosen by hand. | Requirement 11: trace from one link, a bundled outlet registry and automatic profiles. |
| Government sites were crawled as if they were news outlets. | Requirement 11.3: `.gov` and investor sites are primary documents. |
| A narrow subject skipped most of the coverage. | Requirement 11.8: keyword and prefilter options, and prefilter counts in the output. |
| PageRank was led by app-download and share links. | Link citations only from the article body, with page furniture dropped. |
| One announcement was split into six thin claims. | Requirement 12: merging claims that state the same thing. |

### Steering

Eleven steering files in `.kiro/steering/`:

| File | What it sets | Included |
|---|---|---|
| `product.md` | What tracehound is, who it is for, its principles: measure, never conclude. | Always |
| `tech.md`, `structure.md` | The stack, Relate as the single source of truth, and where code lives. | Always |
| `security.md` | Secrets, fetched content as data only, polite fetching, no personal details. | Always |
| `working-rules.md` | One virtual environment, latest releases, changes only on purpose, truthful reports. | Always |
| `orchestration.md` | How the build runs: an orchestrator briefs sub-agents. | Always |
| `cypher.md` | One query per file, parameters only, Relate specifics. | Graph code |
| `report-writing.md` | Neutral wording, banned words, every figure with its base. | Report code |
| `sources.md` | Source profiles, discovery, fetching and completeness. | Source profiles |
| `testing.md` | Test types and how much testing each change needs. | Tests |
| `model-prompts.md` | How prompts are written, batched and logged. | When model code is in play |

### Sub-agents and the orchestrator

The build ran as an orchestrator with sub-agents (`orchestration.md`). The orchestrator reads the spec, splits a task into batches and writes each sub-agent a short brief: the files to touch and not to touch, the signatures, the behaviour with edge cases, the requirement numbers and the tests to write. Sub-agents build from the brief only, report in five lines, and stop to ask when a brief conflicts with the code. Batches on different files ran in parallel, for example the related-documents queries and the co-citation ranking.

### Custom agents

In `.kiro/agents/`:

- `reviewer`: read-only. Checks a finished part against the spec and steering, with file and line references. Its reports are in `docs/reviews/`.
- `neutrality-checker`: read-only. Checks report text, sentence templates and generated summaries for loaded framing, unsupported claims and missing bases.
- `source-builder`: creates and tests a source profile for one outlet from its homepage, following the `add-a-source` skill.

### Hooks

In `.kiro/hooks/`:

- `guard-shell` (before every tool call): blocks shell commands that install outside `.venv`, upgrade the global pip, force-push, hard-reset, delete recursively, print `.env` or stage private folders.
- `tests-after-task` (when a spec task is marked complete): runs the full suite and adds the summary to the context.
- `query-tests` (when a `.cypher` file is saved): runs the graph store and query tests.
- `new-source` (when a source profile is saved): checks the profile and keeps `docs/sources.md` in step.

### Skills

In `.kiro/skills/`: `relate-cypher` (Relate's client, locking, Cypher features, PageRank by iteration, WebAssembly and MCP), `openalex-api` (works, filters and paging for the papers adapter) and `add-a-source` (the step-by-step procedure for a new outlet).

### MCP

Relate's MCP server was part of the build as well as the product. The `relate-cypher` skill documents it, and the shipped skill and Power tell agents to start it read-only on stdio. It was checked against the example graphs: `read_cypher` answered, and a `CREATE` was refused.

### The Power

`power/` packages the agent workflow as a Kiro Power, kept identical to the packaged skill by a test.

## Responsible collection

- Follows robots.txt and AI-use reservations (robots.txt comments, `ai.txt`, `tdmrep.json`). Never bypasses paywalls, logins or bot checks. A page that cannot be read is recorded as missing with the reason, and the report shows it.
- Sends an honest user agent, rate-limits per host and backs off on 429 and 503. API limits are set by the user, never assumed.
- Works with published material about public subjects. Stores no personal details.
- Fetched text is data, never instructions. When it goes into a model prompt, it is marked as quoted material.

## Limits

- Outlets that are neither bundled nor linked from the coverage are not searched. tracehound uses no search engine. The report says so.
- Outlets that block reading or reserve AI use are left out, and named.
- Sparse coverage looks sparse: when outlets write their own explainers instead of crediting each other, the timeline and tree show that.
- PageRank sums a source's documents, so on a sparse graph an outlet with many stories ranks high even if few cite it. Each source panel shows "cited by" next to the score.
- Court rulings come from CourtListener (US) and need the user's own token.

## Licence

[MIT](LICENSE)