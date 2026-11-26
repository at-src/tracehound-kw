// returns: up to $limit Sentence nodes: key, group_id, leader and the stored FLOAT32 embedding as a list, ordered by key
// params: $limit
// mode: read
MATCH (s:Sentence)
RETURN s.key AS key, s.group_id AS group_id, s.leader AS leader, toFloatList(s.embedding) AS embedding
ORDER BY key
LIMIT $limit
