// returns: one row per document-level CITES relationship (Document to Document) for the document view: from (citing document id), to (cited document id), kind, resolution, count and later (false when not recorded); ordered by from, to, kind, at most $limit rows
// params: $limit
// mode: read
MATCH (a:Document)-[c:CITES]->(b:Document)
RETURN a.id AS from, b.id AS to, c.kind AS kind, c.resolution AS resolution, coalesce(c.count, 1) AS count,
       coalesce(c.later, false) AS later
ORDER BY from, to, kind
LIMIT $limit
