// returns: at most one row for Document $id: id, direct (distinct other counted documents with a CITES relationship to it) and total (distinct other counted documents that reach it along CITES within 6 hops)
// params: $id
// mode: read
MATCH (d:Document {id: $id})
OPTIONAL MATCH (d)<-[:CITES]-(c:Document {counted: true})
WHERE c <> d
WITH d, count(DISTINCT c) AS direct
OPTIONAL MATCH ANY SHORTEST (d)<-[:CITES]-{1,6}(y:Document {counted: true})
WHERE y <> d
WITH d, direct, count(DISTINCT y) AS total
RETURN d.id AS id, direct, total
