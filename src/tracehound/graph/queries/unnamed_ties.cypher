// returns: one row per Source with at least one counted document that has unnamed sources: source (its key) and documents (its counted documents with unnamed_sources above 0), the weight of its edge to the unnamed-sources placeholder; ordered by source, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
WHERE coalesce(d.unnamed_sources, 0) > 0
RETURN s.key AS source, count(DISTINCT d) AS documents
ORDER BY source
LIMIT $limit
