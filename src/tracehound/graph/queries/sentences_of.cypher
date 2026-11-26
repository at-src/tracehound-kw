// returns: one row per Sentence node of Document $id: key, doc (the document id), index, text, published_at, group_id, leader and the stored FLOAT32 embedding as a list; ordered by index, then key
// params: $id
// mode: read
MATCH (d:Document {id: $id})-[:HAS_SENTENCE]->(s:Sentence)
RETURN s.key AS key, d.id AS doc, s.index AS index, s.text AS text, s.published_at AS published_at,
       s.group_id AS group_id, s.leader AS leader, toFloatList(s.embedding) AS embedding
ORDER BY index, key
