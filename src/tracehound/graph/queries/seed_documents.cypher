// returns: one row per Document found from a seed URL (found_by 'seed'): id, headline, source (key of the publishing source, the smallest when several), date and url; ordered by date, then id, at most $limit rows
// params: $limit
// mode: read
MATCH (d:Document {found_by: 'seed'})
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH d, min(s.key) AS source
RETURN d.id AS id, d.headline AS headline, source, d.date AS date, d.url AS url
ORDER BY date, id
LIMIT $limit
