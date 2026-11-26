// does: writes the members' pr into the score property of $variant (main: pagerank; d50, d95, unweighted: pagerank_<variant>), clears that property on every other Document and Source, and removes the working properties
// params: $variant
// mode: write
MATCH (v)
WHERE v:Document OR v:Source
WITH v, CASE WHEN v.pr_member = true THEN v.pr ELSE null END AS value
SET v.pagerank            = CASE WHEN $variant = 'main' THEN value ELSE v.pagerank END,
    v.pagerank_d50        = CASE WHEN $variant = 'd50' THEN value ELSE v.pagerank_d50 END,
    v.pagerank_d95        = CASE WHEN $variant = 'd95' THEN value ELSE v.pagerank_d95 END,
    v.pagerank_unweighted = CASE WHEN $variant = 'unweighted' THEN value ELSE v.pagerank_unweighted END
REMOVE v.pr_member, v.pr, v.pr_next, v.pr_out
