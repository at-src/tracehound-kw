// does: merges Source nodes from $rows by key under the merge rules (Component 1.5): in_corpus stays true once true, a cited-only row (in_corpus false) sets only unset properties, and a null never clears a stored value; the same rows give the same graph
// params: $rows
// mode: write
UNWIND $rows AS r
// The subquery runs once per row, so a later row for the same key sees what an earlier row wrote,
// in the same batch as in a later one.
CALL (r) {
MERGE (s:Source {key: r.key})
WITH s, r, NOT coalesce(r.in_corpus, false) AS fill
// fill: a cited-only row fills only unset properties. Otherwise the row's value wins,
// and a null in the row leaves the stored value.
SET s.in_corpus     = coalesce(s.in_corpus, false) OR coalesce(r.in_corpus, false),
    s.name          = coalesce(CASE WHEN fill THEN s.name END, r.name, s.name),
    s.region        = coalesce(CASE WHEN fill THEN s.region END, r.region, s.region),
    s.kind          = coalesce(CASE WHEN fill THEN s.kind END, r.kind, s.kind),
    s.access_status = coalesce(CASE WHEN fill THEN s.access_status END, r.access_status, s.access_status),
    s.access_note   = coalesce(CASE WHEN fill THEN s.access_note END, r.access_note, s.access_note)
}
