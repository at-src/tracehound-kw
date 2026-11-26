// returns: one row per relationship for the explorer export: type, start node label and key, end node label and key, properties map; HAS_TEXT and HAS_SENTENCE, and any relationship touching a Text or Sentence node, are left out; ordered by type, start, end, kind
// params: none
// mode: read
MATCH (a)-[r]->(b)
WHERE NOT type(r) IN ['HAS_TEXT', 'HAS_SENTENCE']
  AND NOT a:Text AND NOT a:Sentence AND NOT b:Text AND NOT b:Sentence
RETURN type(r) AS type,
       labels(a)[0] AS from_label, coalesce(a.id, a.key) AS from_key,
       labels(b)[0] AS to_label, coalesce(b.id, b.key) AS to_key,
       properties(r) AS properties
ORDER BY type, from_label, from_key, to_label, to_key, coalesce(r.kind, '')
