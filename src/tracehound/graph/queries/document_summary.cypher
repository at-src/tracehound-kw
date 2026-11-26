// returns: at most one row for Document $id: id, headline, url, source (key of the publishing source, the smallest when several) and date
// params: $id
// mode: read
MATCH (d:Document {id: $id})
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH d, min(s.key) AS source
RETURN d.id AS id, d.headline AS headline, d.url AS url, source, d.date AS date
