// returns: one row per Source cited by a counted Document, directly or through one of its documents, whether in the corpus or not: key, name, in_corpus, citing (distinct counted documents of other sources that cite it or one of its documents) and counted (all counted documents, the base of citing); rows with citing 0 left out; ordered by citing descending, then key, at most $limit rows
// params: $limit
// mode: read
CALL () {
  OPTIONAL MATCH (d:Document {counted: true})
  RETURN count(d) AS counted
}
MATCH (s:Source)
CALL (s) {
  OPTIONAL MATCH (a:Document {counted: true})-[:CITES]->(s)
  WHERE NOT EXISTS { (s)-[:PUBLISHED]->(a) }
  RETURN collect(DISTINCT a.id) AS direct_ids
}
CALL (s) {
  OPTIONAL MATCH (a:Document {counted: true})-[:CITES]->(:Document)<-[:PUBLISHED]-(s)
  WHERE NOT EXISTS { (s)-[:PUBLISHED]->(a) }
  RETURN collect(DISTINCT a.id) AS via_ids
}
WITH s, counted, direct_ids + [x IN via_ids WHERE NOT x IN direct_ids] AS ids
WITH s, counted, size(ids) AS citing
WHERE citing > 0
RETURN s.key AS key, s.name AS name, coalesce(s.in_corpus, false) AS in_corpus, citing, counted
ORDER BY citing DESC, key
LIMIT $limit
