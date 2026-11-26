// returns: every group leader Sentence: key, group_id, doc_id, index, published_at and the stored FLOAT32 embedding as a list, in creation order (published_at, doc_id, index), for the exact fallback of grouping
// params: none
// mode: read
MATCH (s:Sentence {leader: true})
RETURN s.key AS key, s.group_id AS group_id, s.doc_id AS doc_id, s.index AS index,
       s.published_at AS published_at, toFloatList(s.embedding) AS embedding
ORDER BY coalesce(published_at, '9999'), doc_id, index
