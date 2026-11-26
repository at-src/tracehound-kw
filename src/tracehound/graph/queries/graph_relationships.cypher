// returns: one row per relationship for the explorer export: type, start node label and key, end node label and key, properties map; ordered by type, start, end, kind
// params: none
// mode: read
MATCH (a)-[r]->(b)
RETURN type(r) AS type,
       labels(a)[0] AS from_label, coalesce(a.id, a.key) AS from_key,
       labels(b)[0] AS to_label, coalesce(b.id, b.key) AS to_key,
       properties(r) AS properties
ORDER BY type, from_label, from_key, to_label, to_key, coalesce(r.kind, '')
