# Checks of Relate behaviour used by the design

These checks cover the Relate features, query forms and storage behaviour that the design relies on (Testing Strategy, "Checking Relate behaviour", and open question Q4).

- **Relate version:** `relate-db` 1.3.0 (`relate.__version__` is `1.3.0`). Python 3.12.3 on Windows.
- **Method:** each check ran through the `relate` Python package on scratch stores. The query texts are copied unchanged from the design's Cypher sections. Each query ran once with `EXPLAIN` and once against a small synthetic graph, and the results were compared with values computed independently in Python. The synthetic graph has 15 documents, 5 sources, 2 claims and 1 statement, plus a chain of 9 documents for testing hop bounds. For PageRank the reference is `networkx`.
- **Relate's command-line tool:** installing `relate-db` does not install it. No `relate` executable is on `PATH` or in `.venv/Scripts`. For that reason, `EXPLAIN` ran through the Python package and not through `relate serve --mcp`. This answers the first part of Q4.

Result values: **works** means the behaviour matches the design. **differs** means Relate behaves differently from what the design states. **info** means the behaviour was recorded for later tasks, and the design states nothing that it contradicts.

## Checks

| # | Statement form | Result | Design section |
|---|---|---|---|
| 1 | `EXPLAIN` of every query in the design's Cypher sections: `upstream`, `downstream`, `reach`, `claim_reach`, `shortest_path`, `first_reporter`, `origin`, `credit_candidates`, `resolve_credits`, `trim_source_credits`, `event_split`, `later_statements`, `later_statements_by_source`, `upsert_documents`, all seven `pagerank_*` and `source_ranking` | works: each one compiles and returns a plan. `EXPLAIN` of a write leaves the graph unchanged | Cypher sections; Testing Strategy |
| 2 | `EXPLAIN` of a statement with missing parameters | info: no error is raised. The plan carries a `ParameterMissing` notification. A syntax error does raise `ProgrammingError` | Component 1.3 (parameter check) |
| 3 | `CREATE CONSTRAINT <name> IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE`, the same for `Source.key`, `Claim.key`, `Run.id` and `Statement.key`, each run twice | works: running twice is safe. A duplicate key raises `IntegrityError` (`ConstraintValidationFailed`) | Component 1.5 (schema) |
| 4 | `CREATE INDEX … ON (d.canonical_url)`, `CREATE FULLTEXT INDEX … ON EACH [d.headline, d.summary]`, `CREATE VECTOR INDEX … OPTIONS {indexConfig: {`vector.dimensions`: 256, `vector.similarity_function`: 'cosine'}}` | works: `SHOW INDEXES` lists them with types RANGE, FULLTEXT and VECTOR | Component 1.5 (schema) |
| 5 | `UNWIND $rows AS r MERGE (d:Document {id: r.id}) SET … d.embedding = vector(r.embedding, 256, FLOAT32)`, loaded twice | works: the second load leaves every node, relationship and property value the same. `coalesce(d.generation, r.generation)` keeps the first generation | Cypher: an idempotent bulk write |
| 6 | `MATCH p = (d:Document {id: $id})-[:CITES]->{1,6}(u) … min(length(p))` (`upstream`) | works: the depths match a breadth-first search. On a chain of 8 hops, nodes beyond 6 hops are left out | Cypher: tracing queries |
| 7 | `MATCH p = (x:Document {counted: true})-[:CITES]->{1,6}(d:Document {id: $id})` (`downstream`) | works: the depths match a breadth-first search | Cypher: tracing queries |
| 8 | `reach.cypher`: `OPTIONAL MATCH (y:Document {counted: true})-[:CITES]->{1,6}(d) … count(DISTINCT y)` | works on the small graph: direct and total reach match a breadth-first search. **differs on run time**, see note A | Cypher: tracing queries; Performance Considerations |
| 9 | `-[:CITES]->{1,6}`, `-[:CITES*1..6]->` and `-[:CITES]->*` on the 8-hop chain | works: `{1,6}` and `*1..6` count 6 documents; `*` counts 9 (it includes the zero-length match) | Cypher: tracing queries |
| 10 | `MATCH p = SHORTEST 1 (a:Document {id: $from})-[:CITES]->{1,6}(b WHERE b.id = $to OR b.key = $to)` | works: one row with `nodes`, `kinds` and `hops`. A Source target matches by `key`. A path longer than 6 hops, or no path, gives no row | Cypher: tracing queries |
| 11 | `SHORTEST 1 (a)-[:CITES]->+(b)` | works: finds the 8-hop path | Cypher: tracing queries |
| 12 | `NOT EXISTS { (u)-[:CITES]->() }`, `EXISTS { … }`, `COUNT { … }` | works | Cypher: tracing queries |
| 13 | `first_reporter`, `origin`, `claim_reach` | works: the rows match the fixture. `collect(DISTINCT …)` keeps the order in which values are first seen, not a sorted order. See note E | Cypher: tracing queries |
| 14 | `credit_candidates` with `$ids = null` and `$ids = ['d4']` (`UNWIND c.sentence_indexes`, two `OPTIONAL MATCH`es, `collect(t)[0]`) | works: the earliest earlier carrier is chosen as the target, and an unresolved sentence gives `to_id = null` | Cypher: credit resolution |
| 15 | With `autocommit = False`: `resolve_credits` (`MERGE (d)-[n:CITES {kind: r.kind}]->(t)`), then `trim_source_credits` (`WITH old WHERE size(old.sentence_indexes) = 0 DELETE old`), then `commit()`; repeated a second time | works: the resolved edges are created, a credit with no remaining indexes is deleted, and the others keep their unresolved indexes. The second run changes no edges | Cypher: credit resolution; Algorithm A12 |
| 16 | `rollback()` after a `DELETE` inside a transaction | works: the graph is unchanged | Component 1.4 |
| 17 | `MATCH (d:Document)-[c:CITES]->() WHERE d.id IN $ids DELETE c` | works | Component 1.5 (`delete_cites_from`) |
| 18 | `DELETE` of a node that still has relationships | works as Cypher specifies: raises `IntegrityError` `DeleteConnectedNode`. `DETACH DELETE` removes the node and its relationships | Component 1.5 |
| 19 | `CALL (d) { … }`, `CALL { WITH d … }`, `CALL db.labels()`, `CALL (i) { CREATE … } IN TRANSACTIONS OF 3 ROWS` | works | CALL forms |
| 20 | `percentileDisc(x, 0.5)` over all nulls, over a mix of values and nulls, and over no rows | works: all nulls gives null, nulls are skipped in the mix, and no rows gives null | Cypher: before and after the event date |
| 21 | `event_split` with tone present, and with no `tone` property on any document | works: with no tone property, every `median_tone` is null | Cypher: before and after the event date |
| 22 | `later_statements`, `later_statements_by_source` (`Statement`, `MENTIONS`, `m.via IN [...]` on an optional `m`) | works: the counts match the fixture, and the per-source rows sum to the claim row | Algorithm A18 |
| 23 | `CALL db.index.fulltext.queryNodes('document_text', $q) YIELD node, score` | works. info: the plan carries `FeatureDeprecationWarning` (the procedure is deprecated) | Component 1.5 (`search_documents`) |
| 24 | `MATCH (d:Document) SEARCH d IN (FULLTEXT INDEX document_text FOR $q LIMIT 5) SCORE AS score` | works: the same documents and scores as row 23 | Component 1.5 (`search_documents`) |
| 25 | Full-text `$q` given as a quoted phrase `"harbour plan"` | info: raises `ProgrammingError` `SyntaxError` (phrases are not supported). Unquoted words and `OR` work | Component 1.5 (`search_documents`) |
| 26 | Full-text query after `SET` of an indexed property | works: the new text is found | Component 1.5 |
| 27 | `MATCH (d:Document) SEARCH d IN (VECTOR INDEX document_embedding FOR $query_vector LIMIT $k) SCORE AS score`, and `… FOR q.embedding …` with `q` matched first | works: cosine scores, and the exact vector scores 1.0. A vector of the wrong length raises `DataError` `VectorIndexDimensionalityMismatch` | Component 1.5 (`similar_documents`); Q9 |
| 28 | PageRank loop with variants `main` (0.85, weighted), `d50`, `d95` and `unweighted` (`$weighted = false`) | works: for every variant, the largest difference from `networkx` is below 3e-13 and the scores sum to 1 | Cypher: PageRank queries; Property 13 |
| 29 | `pagerank_finish` with `$variant` | works: each run sets only its own property and keeps the others. No working properties are left. An isolated counted document gets a score | Cypher: PageRank queries |
| 30 | `pagerank_init` with no members | info: returns no rows (not `n = 0`) | Algorithm A8 (empty set) |
| 31 | `networkx.pagerank` as the reference | **differs**: see note C | Dependencies; Property 13 |
| 32 | Cursor: `list(conn.execute(...))` | info: each row is a `relate.Record`, a subclass of `dict`. A second `list()` of the same cursor is empty. A write without `RETURN` gives `[]`, `rowcount = -1` and `stats` with 11 counters (`nodes_created`, `relationships_created`, `properties_set`, …) | Component 1.4 |
| 33 | Errors | info: see note D | Component 1.4; Error Scenario 3 |
| 34 | Connection used from another thread | info: raises `ProgrammingError`, `kind = 'WrongThread'` | Component 1.4 |
| 35 | Files of a `.rl` store while a writer holds it, after `flush()`, and after `close()` | **differs**: only `graph.rl` exists. See note B | Component 1.4 (`relate_snapshot`) |
| 36 | Copy of `graph.rl` taken after `close()`, opened with `read_only=True`, then opened writable | works: every read query in this check, and a full dump of nodes and relationships, match the original | `snapshot_store`; Property 3 |
| 37 | Copy of `graph.rl` while a writer holds it | info: fails on Windows with `PermissionError` `[WinError 33] … locked a portion of the file` | `snapshot_store` precondition |
| 38 | `read_only=True` open and close | works: the bytes of `graph.rl` are unchanged | Component 1.4 |
| 39 | Write on a `read_only=True` connection | info: raises `OperationalError`, `kind = 'WriteOnReadOnlyAccessDatabase'`, `gql_status = '42N18'` | Component 1.4 |
| 40 | `read_only=True` open of a missing `.rl` | info: raises `OperationalError` `storage error: database not found: <path>`, and no file is created | Component 1.4 |
| 41 | Process A writable; process B opens writable, then `read_only=True` | info: both of B's opens fail with `storage locked: <path>` | Q4; Error Scenario 3 |
| 42 | Process A `read_only=True`; process B opens writable, then `read_only=True` | info: B's writable open fails with `storage locked: <path>`, and B's read-only open succeeds | Q4 |
| 43 | This process writable; a second process opens `read_only=True`, then writable | info: both fail with `storage locked: <path>` | Q4 |
| 44 | In one process: a second writable connection, or a `read_only=True` connection while a writer is open, or a writable connection while a `read_only=True` connection is open | info: each fails with `storage locked: <path>` | Q4; Algorithms A9 to A11 |
| 45 | In one process: two `read_only=True` connections to one `.rl` file, plus one to its snapshot | works | Algorithm A11 (`diff`), Algorithm A19 |
| 46 | 2,000 documents written by `upsert_documents` in 4 transactions of 500 rows, then 2,000 `CITES` edges from one `UNWIND … MATCH … MERGE` | info: the upsert took 2.5 s and the edges 0.4 s. The `.rl` file is 24,068,096 bytes. See note F | Performance Considerations |
| 47 | `MATCH (s:Sentence) SEARCH s IN (VECTOR INDEX … FOR $v LIMIT $k) SCORE AS score` against a brute-force cosine in Python over the same FLOAT32 values: 3,000 random unit vectors (50 queries, `k = 10`), and 20,000 vectors in 50 tight clusters (20 queries, `k = 20`) | works: exact. No result was missing from the true top `k` in either set. Relate's search reference says the vector index scores every indexed vector and keeps the top `LIMIT`, with ties going to the lower element id. Three nodes with the same vector all scored 1.0. A search took about 8 ms over 3,000 vectors and about 0.14 s over 20,000. See note H | Algorithm A5; Q23 |
| 48 | A `leader = true` filter written four ways: `MATCH (s:Sentence {leader: true})`, `MATCH (s:Sentence WHERE s.leader = true)`, `MATCH (s:Sentence) WHERE s.leader = true` before `SEARCH`, and `WHERE s.leader = true` straight after `SEARCH … SCORE AS score`; then the same filter as `WITH s, score WHERE s.leader = true` after the search | works: the first four forms filter before the `LIMIT`. On 3,000 vectors with one in three a leader, each returned 10 leaders, the same 10 for all four forms. On 20,000 vectors with one in seven a leader, the `WHERE … SEARCH` form returned the same leaders as a brute-force top `k` over leaders only (20 queries, `k = 20`). The `WITH … WHERE` form filters after the `LIMIT` and returned 2 of 10 rows. Relate's reference also documents a `WHERE` inside the search, which applies only to properties the index declares with `WITH [...]` | Algorithm A5; Q23 |
| 49 | The `score` of a cosine vector search, and `vector.similarity.cosine(a, b)` | info: both return `(1 + cosine) / 2`, in the range 0 to 1. The same direction scores 1.0, orthogonal vectors 0.5 and opposite vectors 0.0. Against `(1 + c) / 2` computed in Python on the stored values, the differences were below 3e-8 (FLOAT32 arithmetic). Relate's reference gives the same range | Algorithm A5 |
| 50 | Stored `vector(…, 256, FLOAT32)` values read back with `toFloatList(s.embedding)`, the zero vector, and a search inside an open transaction | info: `toFloatList` returns a list equal to Python's `array('f', values)` rounding of the written values. Returning `s.embedding` itself gives a `relate.Vector` object. An all-zero vector can be stored. As a query vector it returns no rows, and `vector.similarity.cosine` rejects it with `InvalidArgumentValue`. A node created in an uncommitted transaction is found by a search on the same connection | Algorithm A5 |

## Notes

**A. Run time of `reach.cypher`.** The test graph has 2,000 counted documents and 2,000 `CITES` edges, with one outgoing and one incoming edge per document. On it, the total-reach part of `reach.cypher`, `OPTIONAL MATCH (y:Document {counted: true})-[:CITES]->{1,6}(d)` with `d` bound by a label scan, took 99.95 s. The full query took 133.7 s. The plan expands from `y` towards each bound `d`. The same pattern written from the bound end, `OPTIONAL MATCH (d)<-[:CITES]-{1,6}(y:Document {counted: true})`, returned the same counts in 0.19 s. A `CALL (d) { … }` wrapper around that reversed pattern took 0.26 s. A `COUNT { MATCH (y)-[:CITES]->{1,6}(d) … }` form took 114.3 s. With `d` bound by `id` (the `reach_of` and `downstream` case), the forward form took 0.08 s. On the same store, `downstream`, `upstream` and `shortest_path` for one document each took under 0.1 s. Each of these queries starts from a single document matched by `id`.

**B. Files of a `.rl` store.** No `.rl-wal` file or other side file appears at any point: while a writer holds the store, after `flush()`, or after `close()`. Relate's storage documentation says a `.rl` file holds the snapshot and the write-ahead log in one file. After `close()`, a plain copy of that one file reopens with identical query results. Copying while a writer holds the file fails on Windows. Relate refuses a read-only open of a `.rl` file while a writer holds it, so a copy cannot be read beside a writer either. Component 1.4 calls the `.rl-wal` file the write-ahead log that a close folds into the `.rl` file. Relate 1.3.0 creates no such file.

**C. `networkx.pagerank` needs NumPy and SciPy.** With `networkx` 3.7 installed and NumPy not installed, `networkx.pagerank` raises `ModuleNotFoundError: No module named 'numpy'`. The PageRank comparison in row 28 used the pure-Python implementation `networkx.algorithms.link_analysis.pagerank_alg._pagerank_python`, which is a private name. The design's Dependencies section lists `networkx` as the only graph test dependency.

**D. How errors surface.** Every Relate error is a subclass of `relate.Error` (alias `RelateError`, a subclass of `DatabaseError`) and carries `kind`, `gql_status`, `neo4j_code`, `stage` and `retryable`.

| Case | Class | `kind` | `gql_status` | `retryable` | Message |
|---|---|---|---|---|---|
| Store held by another writer or reader, in this process or another | `OperationalError` | `StorageError` | `42000` | `False` | `storage locked: \\?\C:\…\graph.rl` |
| Read-only open of a missing `.rl` | `OperationalError` | `StorageError` | `42000` | `False` | `storage error: database not found: <path>` |
| Missing parameter | `ProgrammingError` | `ParameterMissing` | `42N02` | `False` | `semantic error: ParameterMissing: Expected parameter(s): limit` |
| Syntax error | `ProgrammingError` | `SyntaxError` | `42N06` | `False` | `syntax error: parse error: …` |
| Unknown full-text index | `OperationalError` | `SemanticError` | `22N69` | `False` | `IndexDoesNotExist: nope` |
| Uniqueness violation | `IntegrityError` | `ConstraintVerificationFailed` | `42000` | `False` | `semantic error: ConstraintValidationFailed: ...` |
| Write on a read-only open | `OperationalError` | `WriteOnReadOnlyAccessDatabase` | `42N18` | `False` | `semantic error: WriteOnReadOnlyAccessDatabase: …` |
| Wrong thread | `ProgrammingError` | `WrongThread` | `None` | `None` | `Relate connection used from a thread other than the one that opened it: …` |

A lock error and a missing store share the same class, `kind` and `gql_status`. Only the message prefix `storage locked:` tells them apart. On Windows the path in the message has the `\\?\` prefix. No write-write conflict could be produced with a single connection, so the `retryable = True` case was not observed.

**E. Order inside lists.** `collect(DISTINCT x)` returns values in the order they were first seen. For example, `origin` returned `earliest = ['d2', 'd1']`. Rows are ordered by `ORDER BY`, but lists inside a row follow the match order.

**F. Size of a `.rl` file.** The fixture store of 23 nodes is 1,216,512 bytes. The 2,000-document store with 256-dimension embeddings is 24,068,096 bytes. Relate's storage documentation says a `.rl` file grows to the most space its snapshot and log have needed at once and does not shrink. The Performance Considerations section estimates a few megabytes per snapshot at the target scale.

**G. Read-only opens and writers (Q4).** On a `.rl` file, any open connection blocks a writable open from any process, including the same process, and this includes a `read_only=True` connection. Several read-only connections can be open together. A writer blocks every other open. While Relate's MCP server or any other reader has the run's `.rl` file open, a tracehound stage that writes fails with `storage locked`. The provisional answer in Q4 (stop the server before running any stage or `update`) matches this behaviour.

**H. Vector search for claim grouping (Q23).** Rows 47 to 50 cover the vector `SEARCH` that claim grouping uses. The search is exact, and a filter in the `MATCH` pattern applies before the `LIMIT`. `leader_candidates.cypher` therefore matches `(s:Sentence {leader: true})` and asks for `k` leaders. `k` is the number of leaders, up to `K_ALL = 4096` in `analyse/claims.py`. Because the search is exact, the window misses a leader within reach only when all `k` returned leaders are within reach, so grouping reads every leader (`leader_embeddings.cypher`) only in that case. Scores are `(1 + cosine) / 2`, so grouping converts them back to cosine before the threshold − 0.05 cut. The threshold and ties are then decided on the exact cosine of the stored FLOAT32 values, which `toFloatList` returns.

## Differences from the design

1. **`reach.cypher` run time** (Cypher: tracing queries; Performance Considerations). The design says enumerating paths for reach is fine at the target scale. As written, the query took about 100 s for total reach on 2,000 sparse documents, against 0.19 s for the reversed pattern with the same results (note A).
2. **`.rl-wal` file** (Component 1.4). Relate 1.3.0 keeps the write-ahead log inside the `.rl` file. A snapshot of a closed store is a copy of that one file (note B).
3. **PageRank reference in tests** (Dependencies; Property 13). `networkx.pagerank` needs NumPy and SciPy, and neither is in the listed test dependencies (note C).
4. **Snapshot size** (Performance Considerations). The `.rl` file for 2,000 documents with embeddings is about 24 MB, more than the stated few megabytes per generation (note F).
