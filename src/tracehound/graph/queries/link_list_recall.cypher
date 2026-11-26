// returns: one row per Source with link-list figures: key, name (the source's name, its key when it has no name), in_scope, found, seen_not_kept, not_found and recall (null when nothing was in scope); ordered by key
// params: none
// mode: read
MATCH (s:Source)
WHERE s.linklist_in_scope IS NOT NULL
RETURN s.key AS key, coalesce(s.name, s.key) AS name, s.linklist_in_scope AS in_scope, s.linklist_found AS found,
       s.linklist_seen_not_kept AS seen_not_kept, s.linklist_not_found AS not_found,
       s.linklist_recall AS recall
ORDER BY key

