// returns: one row with delta, the L1 change between pr and pr_next over the members, after copying pr_next into pr
// params: none
// mode: write
MATCH (v:Document|Source)
WHERE v.pr_member = true
WITH collect(v) AS vs, sum(abs(v.pr_next - v.pr)) AS delta
UNWIND vs AS v
SET v.pr = v.pr_next
WITH delta, count(v) AS updated
RETURN delta
