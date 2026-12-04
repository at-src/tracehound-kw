// returns: one row per Claim carried by a dated counted Document: key, label, first_date (earliest carrier date), first_documents (ids of the counted carriers dated first_date) and end_points (ids or keys of the upstream end points those carriers reach along CITES within 6 hops), ordered by first_date and key, at most $limit rows
// params: $limit
// mode: read
MATCH (c:Claim)<-[:CARRIES]-(d:Document {counted: true})
WHERE d.date IS NOT NULL
WITH c, min(d.date) AS first_date
MATCH (c)<-[:CARRIES]-(d:Document {counted: true})
WHERE d.date = first_date
OPTIONAL MATCH ANY SHORTEST (d)-[:CITES]->{1,6}(e)
WHERE NOT EXISTS { (e)-[:CITES]->() }
WITH c, first_date, d, coalesce(e.id, e.key) AS end_point
ORDER BY d.id, end_point
WITH c, first_date, collect(DISTINCT d.id) AS first_documents, collect(DISTINCT end_point) AS end_points
RETURN c.key AS key, c.label AS label, first_date, first_documents, end_points
ORDER BY first_date, key
LIMIT $limit
