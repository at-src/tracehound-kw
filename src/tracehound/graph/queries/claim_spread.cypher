// returns: one row per Claim carried by a counted Document: key, label, documents (distinct counted documents carrying it), sources (distinct sources publishing them), documents_total (all counted documents, the base of documents), sources_total (all sources publishing counted documents, the base of sources), first_date (earliest carrier date, null when no carrier is dated), first_ids, first_sources and first_source_names (the dated carriers with the earliest timestamp, coalesce(published_at, date + 'T23:59:59Z'), several when they tie, by id); ordered by documents descending, then key, at most $limit rows
// params: $limit
// mode: read
CALL () {
  OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
  RETURN count(DISTINCT d) AS documents_total, count(DISTINCT s) AS sources_total
}
MATCH (c:Claim)<-[:CARRIES]-(d:Document {counted: true})
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH documents_total, sources_total, c, d, min(s.key) AS source, min(s.name) AS source_name
WITH documents_total, sources_total, c, d, source, source_name,
     CASE WHEN d.date IS NULL THEN null ELSE coalesce(d.published_at, d.date + 'T23:59:59Z') END AS ts
ORDER BY d.id
WITH documents_total, sources_total, c,
     count(DISTINCT d) AS documents, count(DISTINCT source) AS sources, min(d.date) AS first_date,
     collect({id: d.id, source: source, name: source_name, date: d.date, ts: ts}) AS items
WITH documents_total, sources_total, c, documents, sources, first_date, items,
     reduce(m = null, x IN items |
            CASE WHEN x.date = first_date AND (m IS NULL OR x.ts < m) THEN x.ts ELSE m END) AS first_ts
WITH documents_total, sources_total, c, documents, sources, first_date,
     [x IN items WHERE x.date = first_date AND x.ts = first_ts] AS first
RETURN c.key AS key, c.label AS label, documents, sources, documents_total, sources_total, first_date,
       [x IN first | x.id] AS first_ids, [x IN first | x.source] AS first_sources,
       [x IN first | coalesce(x.name, x.source)] AS first_source_names
ORDER BY documents DESC, key
LIMIT $limit
