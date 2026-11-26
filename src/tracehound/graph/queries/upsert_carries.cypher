// does: merges one CARRIES relationship per row from Document r.doc_id to Claim r.claim_key and sets its sentence indexes and quotes, leaving how unchanged; rows whose document or claim is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (d:Document {id: r.doc_id})
MATCH (c:Claim {key: r.claim_key})
MERGE (d)-[k:CARRIES]->(c)
SET k.sentence_indexes = r.sentence_indexes,
    k.quotes = r.quotes
