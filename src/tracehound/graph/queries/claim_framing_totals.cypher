// returns: one row per Claim carried by a counted Document: key, label, base (CARRIES edges from counted documents, one per carrying document, the base of every count), asserted, hedged (attributed or hedged), denied, label_count (used as a label), none (no framing recorded) and framed (edges with a framing recorded); ordered by base descending, then key, at most $limit rows
// params: $limit
// mode: read
MATCH (c:Claim)<-[k:CARRIES]-(:Document {counted: true})
RETURN c.key AS key, c.label AS label,
       count(k) AS base,
       sum(CASE WHEN k.how = 'asserted' THEN 1 ELSE 0 END) AS asserted,
       sum(CASE WHEN k.how = 'hedged' THEN 1 ELSE 0 END) AS hedged,
       sum(CASE WHEN k.how = 'denied' THEN 1 ELSE 0 END) AS denied,
       sum(CASE WHEN k.how = 'label' THEN 1 ELSE 0 END) AS label_count,
       sum(CASE WHEN k.how IS NULL THEN 1 ELSE 0 END) AS none,
       count(k.how) AS framed
ORDER BY base DESC, key
LIMIT $limit
