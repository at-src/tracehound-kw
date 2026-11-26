// does: merges one CITES relationship per row from Document r.from_id to Document r.to_id, keyed by kind, and sets its resolution, evidence, count, sentence indexes and later flag; rows whose documents are missing, or whose two documents are the same, are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (a:Document {id: r.from_id})
MATCH (b:Document {id: r.to_id})
WHERE a <> b
MERGE (a)-[c:CITES {kind: r.kind}]->(b)
SET c.resolution = r.resolution,
    c.evidence = r.evidence,
    c.count = r.count,
    c.sentence_indexes = r.sentence_indexes,
    c.later = r.later
