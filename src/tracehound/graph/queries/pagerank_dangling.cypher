// returns: one row with dangling, the summed pr of the PageRank members with no outgoing member pair
// params: none
// mode: read
MATCH (v:Document|Source)
WHERE v.pr_member = true AND v.pr_out = 0
RETURN coalesce(sum(v.pr), 0.0) AS dangling
