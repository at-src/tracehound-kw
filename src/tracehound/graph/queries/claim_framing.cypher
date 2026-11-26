// returns: one row per Claim and publishing Source of its counted carriers: key, claim_label, source, source_name, documents (distinct carrying documents), asserted, hedged, denied, label (CARRIES edges by how), none (edges without a how) and base (carrying edges); ordered by key, then source, at most $limit rows
// params: $limit
// mode: read
MATCH (c:Claim)<-[k:CARRIES]-(d:Document {counted: true})<-[:PUBLISHED]-(s:Source)
RETURN c.key AS key, c.label AS claim_label, s.key AS source, s.name AS source_name,
       count(DISTINCT d) AS documents,
       sum(CASE WHEN k.how = 'asserted' THEN 1 ELSE 0 END) AS asserted,
       sum(CASE WHEN k.how = 'hedged' THEN 1 ELSE 0 END) AS hedged,
       sum(CASE WHEN k.how = 'denied' THEN 1 ELSE 0 END) AS denied,
       sum(CASE WHEN k.how = 'label' THEN 1 ELSE 0 END) AS label,
       sum(CASE WHEN k.how IS NULL THEN 1 ELSE 0 END) AS none,
       count(k) AS base
ORDER BY key, source
LIMIT $limit
