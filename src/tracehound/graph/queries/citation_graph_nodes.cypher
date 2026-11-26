// returns: one row per node of the source-level citation graph: id, label, kind ('in_corpus' for every Source with counted documents; 'outside' for every Source without counted documents that counted documents cite directly or through a non-primary Document it published; 'primary' for every primary Document that counted documents cite), region, documents (counted documents published, 0 for the other kinds) and pagerank (for a Source its own score plus the scores of its counted documents; for a primary Document its own score); ordered by id, kind, at most $limit rows
// params: $limit
// mode: read
CALL () {
  MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
  WITH s, count(d) AS documents, sum(coalesce(d.pagerank, 0.0)) AS docs_pagerank
  RETURN s.key AS id, coalesce(s.name, s.key) AS label, 'in_corpus' AS kind, s.region AS region, documents,
         coalesce(s.pagerank, 0.0) + docs_pagerank AS pagerank
  UNION
  MATCH (:Document {counted: true})-[:CITES]->(t:Source)
  WHERE NOT EXISTS { (t)-[:PUBLISHED]->(:Document {counted: true}) }
  RETURN t.key AS id, coalesce(t.name, t.key) AS label, 'outside' AS kind, t.region AS region, 0 AS documents,
         coalesce(t.pagerank, 0.0) AS pagerank
  UNION
  MATCH (:Document {counted: true})-[:CITES]->(b:Document)<-[:PUBLISHED]-(t:Source)
  WHERE coalesce(b.type, '') <> 'primary'
    AND NOT EXISTS { (t)-[:PUBLISHED]->(:Document {counted: true}) }
  RETURN t.key AS id, coalesce(t.name, t.key) AS label, 'outside' AS kind, t.region AS region, 0 AS documents,
         coalesce(t.pagerank, 0.0) AS pagerank
  UNION
  MATCH (:Document {counted: true})-[:CITES]->(b:Document {type: 'primary'})
  RETURN b.id AS id, coalesce(b.headline, b.id) AS label, 'primary' AS kind, null AS region, 0 AS documents,
         coalesce(b.pagerank, 0.0) AS pagerank
}
RETURN id, label, kind, region, documents, pagerank
ORDER BY id, kind
LIMIT $limit
