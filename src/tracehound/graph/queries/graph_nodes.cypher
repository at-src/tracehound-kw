// returns: one row per node for the explorer export: label, key (id or key property), properties as [name, value] pairs sorted by name, without any embedding vector; Text and Sentence nodes (full text and subject sentences, local only) are left out; ordered by label, key
// params: none
// mode: read
MATCH (n)
WHERE NOT n:Text AND NOT n:Sentence
RETURN labels(n)[0] AS label, coalesce(n.id, n.key) AS key,
       [k IN keys(n) WHERE k <> 'embedding' | [k, n[k]]] AS properties
ORDER BY label, key
