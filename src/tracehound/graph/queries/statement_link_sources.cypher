// returns: one row per CITES relationship from a counted Document to a Document whose id is in $ids: from_id and to_id, ordered by from_id and to_id, for finding links to statements' primary documents
// params: $ids
// mode: read
MATCH (d:Document {counted: true})-[:CITES]->(p:Document)
WHERE p.id IN $ids
RETURN DISTINCT d.id AS from_id, p.id AS to_id
ORDER BY from_id, to_id
