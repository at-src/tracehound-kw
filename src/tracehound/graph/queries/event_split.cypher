// returns: one row per Source and side of the event date $event ('before' when dated earlier, 'after' when dated on or later, 'undated'), so every counted Document falls on exactly one side: source, source_name, side, documents (the base), estimated, rated, median_tone, carrying_edges (the base of the framing counts), asserted, hedged, denied, label, citations_made and first_carriers (distinct claims for which one of these documents is among the first carriers: dated the claim's earliest carrier date, with the earliest timestamp among the carriers of that date); ordered by source, then side, at most $limit rows
// params: $event, $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
WITH s, d,
     CASE WHEN d.date IS NULL THEN 'undated' WHEN d.date < $event THEN 'before' ELSE 'after' END AS side
CALL (d) {
  OPTIONAL MATCH (d)-[k:CARRIES]->(:Claim)
  RETURN count(k) AS edges,
         sum(CASE WHEN k.how = 'asserted' THEN 1 ELSE 0 END) AS d_asserted,
         sum(CASE WHEN k.how = 'hedged' THEN 1 ELSE 0 END) AS d_hedged,
         sum(CASE WHEN k.how = 'denied' THEN 1 ELSE 0 END) AS d_denied,
         sum(CASE WHEN k.how = 'label' THEN 1 ELSE 0 END) AS d_label
}
CALL (d) {
  OPTIONAL MATCH (d)-[c:CITES]->()
  RETURN count(c) AS made
}
CALL (d) {
  MATCH (d)-[:CARRIES]->(c:Claim)
  MATCH (c)<-[:CARRIES]-(o:Document {counted: true})
  WHERE d.date IS NOT NULL AND o.date IS NOT NULL
  WITH d, c, min(o.date) AS first_date,
       collect({date: o.date, ts: coalesce(o.published_at, o.date + 'T23:59:59Z')}) AS carriers
  WITH d, c, first_date,
       reduce(m = null, x IN carriers |
              CASE WHEN x.date = first_date AND (m IS NULL OR x.ts < m) THEN x.ts ELSE m END) AS first_ts
  WHERE d.date = first_date AND coalesce(d.published_at, d.date + 'T23:59:59Z') = first_ts
  RETURN collect(c.key) AS firsts
}
WITH s, side,
     count(d) AS documents,
     sum(CASE WHEN coalesce(d.date_estimated, false) THEN 1 ELSE 0 END) AS estimated,
     count(d.tone) AS rated,
     percentileDisc(d.tone, 0.5) AS median_tone,
     sum(edges) AS carrying_edges,
     sum(d_asserted) AS asserted, sum(d_hedged) AS hedged, sum(d_denied) AS denied, sum(d_label) AS label,
     sum(made) AS citations_made,
     collect(firsts) AS first_lists
RETURN s.key AS source, s.name AS source_name, side, documents, estimated, rated, median_tone,
       carrying_edges, asserted, hedged, denied, label, citations_made,
       size(reduce(acc = [], l IN first_lists | acc + [k IN l WHERE NOT k IN acc])) AS first_carriers
ORDER BY source, side
LIMIT $limit
