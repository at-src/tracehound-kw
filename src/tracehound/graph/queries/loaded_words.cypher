// returns: one row per Source with counted Documents: source, name, documents (the base), documents_with_loaded (documents with at least one loaded word) and loaded_total (loaded words summed over its documents); ordered by source, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
RETURN s.key AS source, s.name AS name,
       count(d) AS documents,
       sum(CASE WHEN coalesce(d.loaded_words_total, 0) > 0 THEN 1 ELSE 0 END) AS documents_with_loaded,
       sum(coalesce(d.loaded_words_total, 0)) AS loaded_total
ORDER BY source
LIMIT $limit
