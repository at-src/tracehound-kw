// returns: one row per Source without a region that published counted Documents: key, name and documents (its counted documents); ordered by key, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
WHERE s.region IS NULL
RETURN s.key AS key, s.name AS name, count(d) AS documents
ORDER BY key
LIMIT $limit
