// returns: one row per pair of regions (the publishing Source's region, 'unknown' when it has none or it is empty) whose CARRIES edges from counted Documents both reach $min_n: region_a and region_b (region_a sorts first), edges_a and edges_b (the bases), hedged_a and hedged_b (edges attributed or hedged), share_a and share_b (hedged over edges) and difference (absolute difference of the shares); ordered by difference descending, then region_a, region_b, at most $limit rows
// params: $min_n, $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})-[k:CARRIES]->(:Claim)
WITH CASE WHEN s.region IS NULL OR s.region = '' THEN 'unknown' ELSE s.region END AS region, k
WITH region, count(k) AS edges, sum(CASE WHEN k.how = 'hedged' THEN 1 ELSE 0 END) AS hedged
WHERE edges >= $min_n
WITH collect({region: region, edges: edges, hedged: hedged}) AS regions
UNWIND regions AS a
UNWIND regions AS b
WITH a, b
WHERE a.region < b.region
WITH a, b, toFloat(a.hedged) / a.edges AS share_a, toFloat(b.hedged) / b.edges AS share_b
RETURN a.region AS region_a, b.region AS region_b, a.edges AS edges_a, b.edges AS edges_b,
       a.hedged AS hedged_a, b.hedged AS hedged_b, share_a, share_b, abs(share_a - share_b) AS difference
ORDER BY difference DESC, region_a, region_b
LIMIT $limit
