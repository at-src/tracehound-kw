// does: merges one PUBLISHED relationship per row from Source r.source_key to Document r.document_id; rows whose source or document is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (s:Source {key: r.source_key})
MATCH (d:Document {id: r.document_id})
MERGE (s)-[:PUBLISHED]->(d)
