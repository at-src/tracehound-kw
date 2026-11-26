// does: computes one PageRank iteration into pr_next on every member: teleport share, damped in-flow from citing members by pair weight over out-weight, and the dangling mass spread evenly
// params: $damping, $n, $dangling, $weighted
// mode: write
MATCH (v:Document|Source)
WHERE v.pr_member = true
OPTIONAL MATCH (u)-[r:CITES]->(v)
WHERE u.pr_member = true AND u <> v
WITH v, u, sum(r.count) AS pair_weight
WITH v, collect(CASE WHEN u IS NULL THEN null
                     ELSE {pr: u.pr, out: u.pr_out, w: CASE WHEN $weighted THEN pair_weight ELSE 1 END} END) AS ins
SET v.pr_next = (1.0 - $damping) / $n
              + $damping * (reduce(acc = 0.0, x IN ins | acc + x.pr * x.w / x.out) + $dangling / $n)
