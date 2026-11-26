// returns: one row: the number of Sentence nodes (sentences) and of those that lead a group (leaders), for sizing leader_candidates
// params: none
// mode: read
MATCH (s:Sentence)
RETURN count(s) AS sentences, count(CASE WHEN s.leader = true THEN 1 END) AS leaders
