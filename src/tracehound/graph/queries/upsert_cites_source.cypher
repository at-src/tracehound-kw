// does: merges one CITES relationship per row from Document r.from_id to Source r.to_key, keyed by kind, and sets its resolution, evidence, count, sentence indexes and later flag; rows whose document or source is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (a:Document {id: r.from_id})
MATCH (b:Source {key: r.to_key})
MERGE (a)-[c:CITES {kind: r.kind}]->(b)
SET c.resolution = r.resolution,
    c.evidence = r.evidence,
    c.count = r.count,
    c.sentence_indexes = r.sentence_indexes,
    c.later = r.later
