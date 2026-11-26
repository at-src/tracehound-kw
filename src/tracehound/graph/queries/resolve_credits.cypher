// does: merges one CITES relationship per row from Document r.from_id to Document r.to_id, keyed by kind, for credits of Source r.credited_source resolved through a shared claim: resolution claim_date, the credited source, the resolved sentence indexes and their count, the source credit's evidence and later false; rows whose documents or source credit are missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (d:Document {id: r.from_id})
MATCH (t:Document {id: r.to_id})
MATCH (d)-[old:CITES {kind: r.kind}]->(:Source {key: r.credited_source})
MERGE (d)-[n:CITES {kind: r.kind}]->(t)
SET n.resolution = 'claim_date',
    n.credited_source = r.credited_source,
    n.sentence_indexes = r.sentence_indexes,
    n.count = size(r.sentence_indexes),
    n.evidence = old.evidence,
    n.later = false
