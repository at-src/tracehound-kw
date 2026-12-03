// returns: one row per node upstream of Document $id along reliance citations only (CITES whose purpose includes methodology or result, within 6 hops): node (document id or source key), label (Document or Source), type, status, depth (shortest hops), date, source (publishing source key, or the node's own key for a Source), via_later (some path to it uses a later citation) and end_point (it cites nothing), ordered by depth, date and node, at most $limit rows
// params: $id, $limit
// mode: read
MATCH p = (d:Document {id: $id})(()-[c:CITES WHERE any(x IN coalesce(c.purpose, []) WHERE x IN ['methodology', 'result'])]->()){1,6}(u)
WHERE u <> d
WITH u, min(length(p)) AS depth,
     max(CASE WHEN any(r IN relationships(p) WHERE coalesce(r.later, false)) THEN 1 ELSE 0 END) AS later_hit
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(u)
WITH u, depth, later_hit, min(s.key) AS publisher
WITH u, depth, later_hit, publisher, coalesce(u.id, u.key) AS node
RETURN node, CASE WHEN u:Document THEN 'Document' ELSE 'Source' END AS label, u.type AS type,
       u.status AS status, depth, u.date AS date, coalesce(publisher, u.key) AS source,
       later_hit = 1 AS via_later, NOT EXISTS { (u)-[:CITES]->() } AS end_point
ORDER BY depth, date, node
LIMIT $limit
