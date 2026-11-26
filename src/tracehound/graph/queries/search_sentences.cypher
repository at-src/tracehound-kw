// returns: at most $limit sentences nearest to $vector in the sentence_embedding vector index: id, headline, url, source (key of the publishing source, the smallest when several) and date of the sentence's document, score, sentence key, sentence text, claim (key of the claim whose CARRIES sentence_indexes holds the sentence's index, the smallest when several, else null); ordered by score descending, then id, then key
// params: $vector, $limit
// mode: read
MATCH (x:Sentence)
SEARCH x IN (VECTOR INDEX sentence_embedding FOR $vector LIMIT $limit) SCORE AS score
MATCH (d:Document)-[:HAS_SENTENCE]->(x)
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH d, x, score, min(s.key) AS source
OPTIONAL MATCH (d)-[k:CARRIES]->(c:Claim)
WHERE x.index IN k.sentence_indexes
WITH d, x, score, source, min(c.key) AS claim
RETURN d.id AS id, d.headline AS headline, d.url AS url, source, d.date AS date, score,
       x.key AS key, x.text AS text, claim
ORDER BY score DESC, id, key
LIMIT $limit
