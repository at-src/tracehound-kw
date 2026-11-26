// does: sets the group id of each Sentence r.key and whether it leads its group; rows whose sentence is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (s:Sentence {key: r.key})
SET s.group_id = r.group_id,
    s.leader = r.leader
