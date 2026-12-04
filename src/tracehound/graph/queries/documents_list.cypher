// returns: one row per Document for the document list: id, headline, summary, source (key of the publishing source, the smallest when several), source_name, region, date, date_estimated, type, status, counted, text_status, found_by, access, tone, tone_raters, copies, copy_sources, direct (distinct other counted documents with a CITES relationship to it), total (distinct other counted documents that reach it along CITES within 6 hops) and url; no full text; ordered by id, at most $limit rows
// params: $limit
// mode: read
MATCH (d:Document)
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH d, min(s.key) AS source
OPTIONAL MATCH (p:Source {key: source})
OPTIONAL MATCH (d)<-[:CITES]-(c:Document {counted: true})
WHERE c <> d
WITH d, source, p, count(DISTINCT c) AS direct
OPTIONAL MATCH ANY SHORTEST (d)<-[:CITES]-{1,6}(y:Document {counted: true})
WHERE y <> d
WITH d, source, p, direct, count(DISTINCT y) AS total
RETURN d.id AS id, d.headline AS headline, d.summary AS summary, source, p.name AS source_name,
       p.region AS region, d.date AS date, coalesce(d.date_estimated, false) AS date_estimated,
       d.type AS type, d.status AS status, coalesce(d.counted, false) AS counted,
       d.text_status AS text_status, d.found_by AS found_by, d.access AS access,
       d.tone AS tone, d.tone_raters AS tone_raters, coalesce(d.copies, 0) AS copies,
       coalesce(d.copy_sources, []) AS copy_sources, direct, total, d.url AS url
ORDER BY id
LIMIT $limit
