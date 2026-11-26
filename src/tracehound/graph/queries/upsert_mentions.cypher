// does: merges one MENTIONS relationship per row from Document r.doc_id to Statement r.statement and sets its via (link, phrase or link_and_phrase) and sentence indexes; rows whose document or statement is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (d:Document {id: r.doc_id})
MATCH (st:Statement {key: r.statement})
MERGE (d)-[m:MENTIONS]->(st)
SET m.via = r.via,
    m.sentence_indexes = r.sentence_indexes
