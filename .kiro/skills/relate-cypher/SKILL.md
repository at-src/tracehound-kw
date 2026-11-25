---
name: relate-cypher
description: Reference for using the Relate embedded graph database from Python in tracehound - client behaviour, store locking, limits, Cypher features, indexes, PageRank by iteration, the WASM build and the MCP server. Use when writing or debugging the graph store, query files, schema files or the explorer.
---

# Relate in tracehound

Relate (`relate-db` on PyPI, imported as `relate`) is an embedded graph database queried with Cypher. tracehound keeps one store per run as a single `.rl` file. Check facts here against the current docs at https://relatedb.ai/docs/ when behaviour differs; the docs index is at https://relatedb.ai/docs/llms.txt.

## Python client

- `db = relate.connect("path/graph.rl")` opens or creates a single-file store. `":memory:"` gives an in-memory store.
- `db.execute(query, params)` returns a **cursor**. Convert it with `list(...)` before returning or iterating twice. Rows are dicts keyed by the `RETURN` aliases.
- **A connection belongs to the thread that opened it.** Using it from another thread raises `ProgrammingError` with kind `WrongThread`. Open one connection per thread, or keep all store access on one thread.

## Locking

- One process at a time may open a persistent store for writing. A second writer is refused with `storage locked`.
- A `.rl` file opens only while no writer holds it, `--read-only` included. Finish writing and close the connection before anything else (CLI, MCP server, tests) opens the same file.
- Two transactions writing the same element conflict; the later commit fails and is not retried. Keep writes on one connection.
- Transactions are single-level: no nesting, no savepoints.

## Limits that matter here

- Variable-length paths with an explicit bound (`*1..N`, `{1,N}`) may not exceed the traversal-depth setting (500 hops by default). tracehound bounds reach queries at 6 hops anyway.
- One statement gets a fixed budget of nested evaluation passes (100,000). `CALL { … } IN TRANSACTIONS` over more rows than that fails. Split large loads into several statements of a few thousand rows each.
- No APOC and no graph-algorithm library. PageRank is computed by iterative Cypher (below).

## Writing data

```cypher
// schema/01_document_id.cypher
CREATE INDEX document_id IF NOT EXISTS FOR (d:Document) ON (d.id)
```

```cypher
// load_documents.cypher
UNWIND $rows AS r
MERGE (d:Document {id: r.id})
SET d.headline = r.headline, d.date = r.date, d.url = r.url
```

- Create indexes on lookup keys **before** bulk writes. Without an index on `Document.id`, matching endpoints for 1,700 edges took about 9 seconds; with it, about 0.1 seconds.
- `MERGE` on the key, then `SET` the rest, so loading the same rows twice changes nothing.

## Reading

- Bounded reach: `MATCH (s:Document)-[:CITES]->{1,6}(seed:Document {id: $id}) RETURN count(DISTINCT s) AS reach`
- Shortest path: `MATCH p = SHORTEST 1 (a:Document {id: $from})-[:CITES]->+(b:Document {id: $to}) RETURN length(p) AS hops`. An empty result means no path.
- Full-text: create with `CREATE FULLTEXT INDEX name IF NOT EXISTS FOR (d:Document) ON EACH [d.headline, d.summary]`, query with `CALL db.index.fulltext.queryNodes('name', $q) YIELD node, score`.
- Vector: store with `SET d.emb = vector($values, $dims, FLOAT32)`, index with `CREATE VECTOR INDEX … OPTIONS {indexConfig: {`vector.dimensions`: $dims, `vector.similarity_function`: 'cosine'}}`, query with `MATCH (d:Document) SEARCH d IN (VECTOR INDEX name FOR $query_vector LIMIT $k) SCORE AS score RETURN d.id, score`.
- Give every multi-row query an explicit `ORDER BY` so results are deterministic.

## PageRank by iteration

1. Count nodes `n`; set `pr = 1.0 / n` and each node's out-degree.
2. Repeat: for each node, `pr_next = (1 - d) / n + d * (sum of pr/outdeg over citing nodes + dangling_mass / n)`, with `d = 0.85` and `dangling_mass` the total `pr` of nodes with no outgoing edges. Then `SET pr = pr_next`.
3. Stop when the largest change is below the tolerance or the iteration limit is reached.

Handling dangling nodes explicitly keeps the scores summing to 1, which is what lets the results match `networkx.pagerank`. A 20-iteration Cypher version gave the same top 10 as networkx on a 1,700-node test graph.

## Browser (WASM)

The WASM build opens only `:memory:` or `opfs://` stores and accepts no filesystem path, so it cannot open a `.rl` file. The explorer loads the run's exported graph JSON into an in-memory store inside a dedicated worker. Long statements cannot be cancelled; ending the worker is the only stop.

## MCP

A local agent can query a finished run read-only over stdio:

```
relate serve --mcp stdio --database runs/<run>/graph.rl --read-only
```

This needs the separate `relate` CLI binary, not only the Python package, and it can open the file only after tracehound has closed it.
