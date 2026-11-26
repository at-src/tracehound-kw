// returns: one row per Source with a PageRank score or counted documents: key, name, region, in_corpus, own_pagerank, documents_pagerank (summed over the counted Documents it published), total, documents, total_d50, total_d95, total_unweighted and ranked (the number of such Sources, the base of the ranking); ordered by total descending, then key; at most $limit rows
// params: $limit
// mode: read
CALL () {
  MATCH (r:Source)
  OPTIONAL MATCH (r)-[:PUBLISHED]->(x:Document {counted: true})
  WITH r, count(x) AS published
  WHERE r.pagerank IS NOT NULL OR published > 0
  RETURN count(r) AS ranked
}
MATCH (s:Source)
OPTIONAL MATCH (s)-[:PUBLISHED]->(d:Document {counted: true})
WITH ranked, s, count(d) AS documents,
     sum(coalesce(d.pagerank, 0.0)) AS docs_main,
     sum(coalesce(d.pagerank_d50, 0.0)) AS docs_d50,
     sum(coalesce(d.pagerank_d95, 0.0)) AS docs_d95,
     sum(coalesce(d.pagerank_unweighted, 0.0)) AS docs_unweighted
WHERE s.pagerank IS NOT NULL OR documents > 0
RETURN s.key AS key, s.name AS name, s.region AS region, s.in_corpus AS in_corpus,
       coalesce(s.pagerank, 0.0) AS own_pagerank,
       docs_main AS documents_pagerank,
       coalesce(s.pagerank, 0.0) + docs_main AS total,
       documents,
       coalesce(s.pagerank_d50, 0.0) + docs_d50 AS total_d50,
       coalesce(s.pagerank_d95, 0.0) + docs_d95 AS total_d95,
       coalesce(s.pagerank_unweighted, 0.0) + docs_unweighted AS total_unweighted,
       ranked
ORDER BY total DESC, key
LIMIT $limit
