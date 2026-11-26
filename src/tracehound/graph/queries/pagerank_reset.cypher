// does: removes the working PageRank properties (pr_member, pr, pr_next, pr_out) left on any Document or Source by an earlier run
// params: none
// mode: write
MATCH (v:Document|Source)
WHERE v.pr_member IS NOT NULL
REMOVE v.pr_member, v.pr, v.pr_next, v.pr_out
