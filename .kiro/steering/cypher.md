---
inclusion: fileMatch
fileMatchPattern: ["src/tracehound/graph/**", "tests/**/test_graph*.py"]
---

# Cypher and the graph store

## Graph model

| Node | Key | Main properties |
|---|---|---|
| `Source` | `key` | name, region, kind, in_corpus |
| `Run` | `id` | subject, window, created_at, model usage, rater agreement |
| `Document` | `id` | date, headline, summary, url, type, tone (median rater score), pagerank |
| `Claim` | `key` | label, first_date |
| `Text` | `doc_id` | text (the document's full extracted text) |
| `Sentence` | `key` (`"<doc id>:<index>"`) | doc_id, index, text, published_at, embedding (`vector(256, FLOAT32)`), group_id, leader |

| Relationship | From → to | Properties |
|---|---|---|
| `PUBLISHED` | Source → Document | |
| `CITES` | Document → Document, or Document → Source | kind (`link`, `credit`, `first_credit`, `reference`), resolution |
| `CARRIES` | Document → Claim | how (`asserted`, `hedged`, `denied`, `label`) |
| `HAS_TEXT` | Document → Text | |
| `HAS_SENTENCE` | Document → Sentence | |

`label` means the claim is used as a descriptive tag or noun phrase (for example in a headline) rather than stated, attributed or denied.

`Text` and `Sentence` nodes and their relationships stay in the `.rl` file and are left out of `graph.json` and `report.json`. Full-text indexes cover `Document` headline and summary, `Text.text` and `Sentence.text`; the vector index is on `Sentence.embedding`.

Change this table only together with the spec.

## Query files

- One query per `.cypher` file in `src/tracehound/graph/queries/`, named after its result. The file starts with a comment stating what it returns and which parameters it takes.
- Parameters only (`$topic`, `$rows`). Never build Cypher by string formatting.
- Python loads queries by name through the interface module.

## Writing data

- Create indexes and constraints on lookup keys (`Document.id`, `Source.key`, `Claim.key`) before any bulk write.
- Bulk writes use `UNWIND $rows AS r MERGE …` in batches, never one statement per row.
- Writes are idempotent: loading the same rows twice leaves the graph unchanged.

## Reading data

- The Python client returns a cursor. Convert it with `list(...)` before using or returning results.
- Every query that can return many rows has an explicit `ORDER BY` so results are deterministic, and a `LIMIT` where the caller does not need everything.
- Path queries bound their length (`-[:CITES]->{1,6}`).

## PageRank

- Damping 0.85, a fixed iteration count with a convergence check, dangling nodes handled explicitly so scores always sum to 1.
- Scores are written back onto nodes as a property and read through a saved query.
- networkx is the reference implementation in tests; results must match it within a small tolerance.
