// does: merges one Text node per row by doc_id for Document r.doc_id, sets its text and links the document to it by HAS_TEXT; rows whose document is missing are skipped; the same rows give the same graph
// params: $rows
// mode: write
UNWIND $rows AS r
CALL (r) {
MATCH (d:Document {id: r.doc_id})
MERGE (t:Text {doc_id: r.doc_id})
SET t.text = r.text
MERGE (d)-[:HAS_TEXT]->(t)
}
