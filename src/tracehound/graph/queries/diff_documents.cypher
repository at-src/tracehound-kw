// returns: one row per counted Document for diff: id, source (smallest publishing source key), date, headline and url, ordered by id
// params: none
// mode: read
MATCH (d:Document {counted: true})
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH d, min(s.key) AS source
RETURN d.id AS id, source, d.date AS date, d.headline AS headline, d.url AS url
ORDER BY id
