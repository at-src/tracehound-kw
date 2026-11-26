// returns: one row per node for the explorer export: label, key (id or key property), properties as [name, value] pairs sorted by name, without the embedding vector; ordered by label, key
// params: none
// mode: read
MATCH (n)
RETURN labels(n)[0] AS label, coalesce(n.id, n.key) AS key,
       [k IN keys(n) WHERE k <> 'embedding' | [k, n[k]]] AS properties
ORDER BY label, key
