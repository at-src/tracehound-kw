// returns: one row per node label present in the graph: label and the number of nodes with it, ordered by label
// params: none
// mode: read
MATCH (n)
RETURN labels(n)[0] AS label, count(n) AS count
ORDER BY label
