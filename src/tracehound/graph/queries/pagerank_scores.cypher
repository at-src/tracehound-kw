// returns: one row per Document or Source with a PageRank score: label, key (Document id or Source key), pagerank, pagerank_d50, pagerank_d95, pagerank_unweighted; ordered by label, then key; at most $limit rows
// params: $limit
// mode: read
MATCH (v:Document|Source)
WHERE v.pagerank IS NOT NULL
RETURN labels(v)[0] AS label, coalesce(v.id, v.key) AS key,
       v.pagerank AS pagerank, v.pagerank_d50 AS pagerank_d50,
       v.pagerank_d95 AS pagerank_d95, v.pagerank_unweighted AS pagerank_unweighted
ORDER BY label, key
LIMIT $limit
