// returns: one row per (credit CITES relationship of a counted Document in $ids, or of every counted Document when $ids is null; credited sentence; claim that sentence carries): from_id, source (credited Source key), kind, sentence_index, claim (null when the sentence carries none), to_id (the earliest counted Document of the credited source carrying that claim, dated no later than the citing document; null when none) and to_ts (its time), ordered by from_id, source, kind and sentence_index
// params: $ids
// mode: read
MATCH (d:Document {counted: true})-[c:CITES]->(s:Source)
WHERE c.kind IN ['credit', 'first_credit'] AND ($ids IS NULL OR d.id IN $ids)
UNWIND c.sentence_indexes AS si
OPTIONAL MATCH (d)-[k:CARRIES]->(cl:Claim)
WHERE si IN k.sentence_indexes
WITH d, c, s, si, cl, coalesce(d.published_at, d.date + 'T23:59:59Z') AS d_ts
OPTIONAL MATCH (s)-[:PUBLISHED]->(t:Document {counted: true})-[:CARRIES]->(cl)
WHERE t <> d AND t.date IS NOT NULL AND d.date IS NOT NULL
  AND coalesce(t.published_at, t.date + 'T00:00:00Z') <= d_ts
WITH d, c, s, si, cl, t
ORDER BY coalesce(t.published_at, t.date + 'T00:00:00Z'), t.id
WITH d, c, s, si, cl, collect(t)[0] AS target
RETURN d.id AS from_id, s.key AS source, c.kind AS kind, si AS sentence_index, cl.key AS claim,
       target.id AS to_id, coalesce(target.published_at, target.date + 'T00:00:00Z') AS to_ts
ORDER BY from_id, source, kind, sentence_index
