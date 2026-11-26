// returns: at most $limit other documents whose Sentence nodes are nearest to the Sentence nodes of Document $id in the sentence_embedding vector index (each sentence of $id asks for its $limit * 4 nearest sentences of other documents), one row per document with its best score ((1 + cosine) / 2): id, headline, url, source (key of the publishing source, the smallest when several), date, score; ordered by score descending, then id
// params: $id, $limit
// mode: read
MATCH (:Document {id: $id})-[:HAS_SENTENCE]->(x:Sentence)
CALL (x) {
  MATCH (y:Sentence)
  WHERE y.doc_id <> $id
  SEARCH y IN (VECTOR INDEX sentence_embedding FOR x.embedding LIMIT $limit * 4) SCORE AS score
  RETURN y, score
}
MATCH (d:Document)-[:HAS_SENTENCE]->(y)
WHERE d.id <> $id
WITH d, max(score) AS score
ORDER BY score DESC, d.id
LIMIT $limit
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH d, score, min(s.key) AS source
RETURN d.id AS id, d.headline AS headline, d.url AS url, source, d.date AS date, score
ORDER BY score DESC, id
LIMIT $limit
