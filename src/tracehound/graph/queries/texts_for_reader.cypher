// returns: one row per Document read in full or in part (text_status 'full' or 'partial') that has a Text node: id (the document id) and text (its full extracted text); ordered by id
// params: none
// mode: read
MATCH (d:Document)-[:HAS_TEXT]->(t:Text)
WHERE d.text_status IN ['full', 'partial']
RETURN d.id AS id, t.text AS text
ORDER BY id
