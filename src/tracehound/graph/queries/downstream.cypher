// returns: one row per counted Document downstream of Document $id (it reaches $id along CITES within 6 hops): id, source, depth (shortest hops), date, headline, url and copies, ordered by depth, date and id, at most $limit rows
// params: $id, $limit
// mode: read
MATCH p = ANY SHORTEST (d:Document {id: $id})<-[:CITES]-{1,6}(x:Document {counted: true})
WHERE x <> d
WITH x, min(length(p)) AS depth
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(x)
WITH x, depth, min(s.key) AS source
RETURN x.id AS id, source, depth, x.date AS date, x.headline AS headline, x.url AS url, x.copies AS copies
ORDER BY depth, date, id
LIMIT $limit
