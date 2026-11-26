// returns: one row per Source with counted Documents: source, name, documents (the base), documents_with_unnamed (documents with at least one unnamed source) and unnamed_total (unnamed sources summed over its documents); ordered by source, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
RETURN s.key AS source, s.name AS name,
       count(d) AS documents,
       sum(CASE WHEN coalesce(d.unnamed_sources, 0) > 0 THEN 1 ELSE 0 END) AS documents_with_unnamed,
       sum(coalesce(d.unnamed_sources, 0)) AS unnamed_total
ORDER BY source
LIMIT $limit
