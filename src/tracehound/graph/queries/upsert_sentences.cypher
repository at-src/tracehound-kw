// does: merges one Sentence node per row by key for Document r.doc_id, sets its document id, index, text, time and 256-value embedding, and links the document to it by HAS_SENTENCE; rows whose document is missing are skipped; the same rows give the same graph
// params: $rows
// mode: write
UNWIND $rows AS r
CALL (r) {
MATCH (d:Document {id: r.doc_id})
MERGE (s:Sentence {key: r.key})
SET s.doc_id = r.doc_id,
    s.index = r.index,
    s.text = r.text,
    s.published_at = r.published_at,
    s.embedding = vector(r.embedding, 256, FLOAT32)
MERGE (d)-[:HAS_SENTENCE]->(s)
}
