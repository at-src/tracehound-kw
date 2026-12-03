// returns: one row per other Document cited together with Document $id by at least one counted Document: id, together (distinct counted documents citing both) and citing (their ids, sorted), ordered by together descending and id, at most $limit rows
// params: $id, $limit
// mode: read
MATCH (d:Document {id: $id})<-[:CITES]-(c:Document {counted: true})-[:CITES]->(o:Document)
WHERE o <> d
WITH DISTINCT o, c.id AS citer
ORDER BY citer
WITH o, collect(citer) AS citing
RETURN o.id AS id, size(citing) AS together, citing
ORDER BY together DESC, id
LIMIT $limit
