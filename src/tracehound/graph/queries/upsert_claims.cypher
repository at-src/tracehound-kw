// does: merges one Claim node per row by key and sets its label and sentence group ids; the generation of first naming is kept; the same rows give the same graph
// params: $rows
// mode: write
UNWIND $rows AS r
MERGE (c:Claim {key: r.key})
SET c.label = r.label,
    c.groups = r.groups,
    c.generation = coalesce(c.generation, r.generation)
