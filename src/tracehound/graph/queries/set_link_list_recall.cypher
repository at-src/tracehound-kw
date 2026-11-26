// does: sets the link-list figures (linklist_in_scope, linklist_found, linklist_seen_not_kept, linklist_not_found, linklist_recall) on Source r.key from $rows; rows whose source is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (s:Source {key: r.key})
SET s.linklist_in_scope      = r.in_scope,
    s.linklist_found         = r.found,
    s.linklist_seen_not_kept = r.seen_not_kept,
    s.linklist_not_found     = r.not_found,
    s.linklist_recall        = r.recall
