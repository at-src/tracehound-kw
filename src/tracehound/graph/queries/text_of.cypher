// returns: at most one row for the Text node of Document $id: id (the document id) and text (its full extracted text)
// params: $id
// mode: read
MATCH (d:Document {id: $id})-[:HAS_TEXT]->(t:Text)
RETURN d.id AS id, t.text AS text
ORDER BY id
LIMIT 1
