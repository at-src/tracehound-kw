// returns: one row per date and region (the publishing Source's region, 'unknown' when it has none or it is empty) of dated counted Documents: date, region, documents (the base) and estimated (those with an estimated date); ordered by date, then region, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
WHERE d.date IS NOT NULL
RETURN d.date AS date, CASE WHEN s.region IS NULL OR s.region = '' THEN 'unknown' ELSE s.region END AS region,
       count(d) AS documents,
       sum(CASE WHEN coalesce(d.date_estimated, false) THEN 1 ELSE 0 END) AS estimated
ORDER BY date, region
LIMIT $limit
