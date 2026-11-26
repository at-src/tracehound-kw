// returns: one row with n, the number of PageRank members, after setting each member's pr to 1/n, pr_next to 0 and pr_out to its out-weight over member pairs (summed CITES counts when $weighted, else 1 per pair; no self-loops)
// params: $weighted
// mode: write
MATCH (v:Document|Source)
WHERE v.pr_member = true
OPTIONAL MATCH (v)-[r:CITES]->(w)
WHERE w.pr_member = true AND w <> v
WITH v, w, sum(r.count) AS pair_weight
WITH v, sum(CASE WHEN w IS NULL THEN 0 WHEN $weighted THEN pair_weight ELSE 1 END) AS out
WITH collect({node: v, out: out}) AS members
WITH members, size(members) AS n
UNWIND members AS m
WITH m.node AS v, m.out AS out, n
SET v.pr = 1.0 / n, v.pr_out = out, v.pr_next = 0.0
RETURN n, count(*) AS members
