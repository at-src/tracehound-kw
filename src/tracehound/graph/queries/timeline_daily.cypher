// returns: one row per date and Source of dated counted Documents: date, source, documents (the base) and estimated (those with an estimated date); ordered by date, then source, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
WHERE d.date IS NOT NULL
RETURN d.date AS date, s.key AS source,
       count(d) AS documents,
       sum(CASE WHEN coalesce(d.date_estimated, false) THEN 1 ELSE 0 END) AS estimated
ORDER BY date, source
LIMIT $limit
