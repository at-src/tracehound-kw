// returns: one row per Source that published counted Documents, for run comparison: key, name, region, documents (the base), read_full and estimated; ordered by key
// params: none
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
RETURN s.key AS key, s.name AS name, s.region AS region, count(DISTINCT d) AS documents,
       sum(CASE WHEN d.text_status = 'full' THEN 1 ELSE 0 END) AS read_full,
       sum(CASE WHEN coalesce(d.date_estimated, false) THEN 1 ELSE 0 END) AS estimated
ORDER BY key
