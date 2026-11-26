// returns: up to $k group leaders nearest to $vector by the sentence_embedding vector index (exact search; the leader filter applies before LIMIT): key, group_id, doc_id, index, published_at (creation order), score ((1 + cosine) / 2) and the stored FLOAT32 embedding as a list, ordered by score, then creation order
// params: $vector, $k
// mode: read
MATCH (s:Sentence {leader: true})
SEARCH s IN (VECTOR INDEX sentence_embedding FOR $vector LIMIT $k) SCORE AS score
RETURN s.key AS key, s.group_id AS group_id, s.doc_id AS doc_id, s.index AS index,
       s.published_at AS published_at, score, toFloatList(s.embedding) AS embedding
ORDER BY score DESC, coalesce(published_at, '9999'), doc_id, index
LIMIT $k
