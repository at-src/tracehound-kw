// returns: one row per region (the publishing Source's region, 'unknown' when it has none or it is empty) with counted Documents: region, sources (distinct publishing sources), documents (dated and undated, the base), rated (the base of median_tone), median_tone, carrying_edges (the base of the framing counts), asserted, hedged, denied, label and citing_primary (documents citing at least one primary document); ordered by region, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
WITH CASE WHEN s.region IS NULL OR s.region = '' THEN 'unknown' ELSE s.region END AS region, s, d
CALL (d) {
  OPTIONAL MATCH (d)-[k:CARRIES]->(:Claim)
  RETURN count(k) AS edges,
         sum(CASE WHEN k.how = 'asserted' THEN 1 ELSE 0 END) AS d_asserted,
         sum(CASE WHEN k.how = 'hedged' THEN 1 ELSE 0 END) AS d_hedged,
         sum(CASE WHEN k.how = 'denied' THEN 1 ELSE 0 END) AS d_denied,
         sum(CASE WHEN k.how = 'label' THEN 1 ELSE 0 END) AS d_label
}
WITH region, s, d, edges, d_asserted, d_hedged, d_denied, d_label,
     CASE WHEN EXISTS { (d)-[:CITES]->(:Document {type: 'primary'}) } THEN 1 ELSE 0 END AS cites_primary
RETURN region,
       count(DISTINCT s) AS sources,
       count(d) AS documents,
       count(d.tone) AS rated,
       percentileDisc(d.tone, 0.5) AS median_tone,
       sum(edges) AS carrying_edges,
       sum(d_asserted) AS asserted, sum(d_hedged) AS hedged, sum(d_denied) AS denied, sum(d_label) AS label,
       sum(cites_primary) AS citing_primary
ORDER BY region
LIMIT $limit
