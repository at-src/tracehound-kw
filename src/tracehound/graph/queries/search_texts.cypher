// returns: at most $limit documents matching full-text query $q in the document_text index (headline and summary) or the text_fulltext index (full text), one row per document with its best score: id, headline, url, source (key of the publishing source, the smallest when several), date, score; ordered by score descending, then id
// params: $q, $limit
// mode: read
CALL () {
  MATCH (d:Document)
  SEARCH d IN (FULLTEXT INDEX document_text FOR $q LIMIT $limit) SCORE AS score
  RETURN d, score
  UNION ALL
  MATCH (t:Text)
  SEARCH t IN (FULLTEXT INDEX text_fulltext FOR $q LIMIT $limit) SCORE AS score
  MATCH (d:Document)-[:HAS_TEXT]->(t)
  RETURN d, score
}
WITH d, max(score) AS score
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH d, score, min(s.key) AS source
RETURN d.id AS id, d.headline AS headline, d.url AS url, source, d.date AS date, score
ORDER BY score DESC, id
LIMIT $limit
