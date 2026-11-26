// returns: one row per counted Document: id, source, headline, date, copies, direct (distinct other counted documents with a CITES relationship to it) and total (distinct other counted documents that reach it along CITES within 6 hops), ordered by total and direct descending, then id, at most $limit rows
// params: $limit
// mode: read
MATCH (d:Document {counted: true})
OPTIONAL MATCH (d)<-[:CITES]-(c:Document {counted: true})
WHERE c <> d
WITH d, count(DISTINCT c) AS direct
OPTIONAL MATCH (d)<-[:CITES]-{1,6}(y:Document {counted: true})
WHERE y <> d
WITH d, direct, count(DISTINCT y) AS total
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH d, direct, total, min(s.key) AS source
RETURN d.id AS id, source, d.headline AS headline, d.date AS date, d.copies AS copies, direct, total
ORDER BY total DESC, direct DESC, id
LIMIT $limit
