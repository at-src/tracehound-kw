// returns: the group leaders among the $k nearest to $vector by the sentence_embedding vector index (exact search; the leader filter applies before LIMIT) whose score ((1 + cosine) / 2) is at least $floor: key, group_id, doc_id, index, published_at (creation order), score and the stored FLOAT32 embedding as a list, ordered by score, then creation order
// params: $vector, $k, $floor
// mode: read
MATCH (s:Sentence {leader: true})
SEARCH s IN (VECTOR INDEX sentence_embedding FOR $vector LIMIT $k) SCORE AS score
WITH s, score
WHERE score >= $floor
RETURN s.key AS key, s.group_id AS group_id, s.doc_id AS doc_id, s.index AS index,
       s.published_at AS published_at, score, toFloatList(s.embedding) AS embedding
ORDER BY score DESC, coalesce(published_at, '9999'), doc_id, index
LIMIT $k
