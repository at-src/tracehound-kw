// returns: one row per pair of regions (the publishing Source's region, 'unknown' when it has none or it is empty) whose rated counted Documents both reach $min_n: region_a and region_b (region_a sorts first), rated_a and rated_b (documents with a tone, the bases), tone_a and tone_b (lower median tone) and difference (absolute difference of the medians); ordered by difference descending, then region_a, region_b, at most $limit rows
// params: $min_n, $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
WITH CASE WHEN s.region IS NULL OR s.region = '' THEN 'unknown' ELSE s.region END AS region, d
WITH region, count(d.tone) AS rated, percentileDisc(d.tone, 0.5) AS tone
WHERE rated >= $min_n
WITH collect({region: region, rated: rated, tone: tone}) AS regions
UNWIND regions AS a
UNWIND regions AS b
WITH a, b
WHERE a.region < b.region
RETURN a.region AS region_a, b.region AS region_b, a.rated AS rated_a, b.rated AS rated_b,
       a.tone AS tone_a, b.tone AS tone_b, abs(a.tone - b.tone) AS difference
ORDER BY difference DESC, region_a, region_b
LIMIT $limit
