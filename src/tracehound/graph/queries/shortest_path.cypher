// returns: at most one row, a shortest CITES path of 1 to 6 hops from Document $from to the Document or Source whose id or key is $to: nodes (document ids or source keys, in path order), kinds (the CITES kind of each hop) and hops; no row means no such path
// params: $from, $to
// mode: read
MATCH p = SHORTEST 1 (a:Document {id: $from})-[:CITES]->{1,6}(b WHERE b.id = $to OR b.key = $to)
WITH p, length(p) AS hops
RETURN hops, [n IN nodes(p) | coalesce(n.id, n.key)] AS nodes, [r IN relationships(p) | r.kind] AS kinds
ORDER BY hops
LIMIT 1
