// returns: one row per other counted Document that cites at least one node (Document or Source) that Document $id also cites along CITES: id, shared (distinct shared cited nodes) and items (their document ids or source keys, sorted), ordered by shared descending and id, at most $limit rows
// params: $id, $limit
// mode: read
MATCH (d:Document {id: $id})-[:CITES]->(x)<-[:CITES]-(o:Document {counted: true})
WHERE o <> d
WITH DISTINCT o, coalesce(x.id, x.key) AS item
ORDER BY item
WITH o, collect(item) AS items
RETURN o.id AS id, size(items) AS shared, items
ORDER BY shared DESC, id
LIMIT $limit
