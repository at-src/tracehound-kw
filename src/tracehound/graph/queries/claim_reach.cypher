// returns: one row per Claim carried by a counted Document: key, label, first_date, documents (distinct counted documents carrying it) and sources (distinct sources publishing them), ordered by key, at most $limit rows
// params: $limit
// mode: read
MATCH (c:Claim)<-[:CARRIES]-(d:Document {counted: true})<-[:PUBLISHED]-(s:Source)
WITH c, count(DISTINCT d) AS documents, count(DISTINCT s) AS sources
RETURN c.key AS key, c.label AS label, c.first_date AS first_date, documents, sources
ORDER BY key
LIMIT $limit
