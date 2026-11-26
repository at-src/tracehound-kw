// returns: one row per source-level edge of the citation graph: from (key of the Source publishing counted citing documents), to (the cited Source's key; the key of the publishing Source, the smallest when several, of a cited non-primary Document; or the id of a cited primary Document), documents (distinct counted citing documents of that Source with a CITES relationship to the node) and kinds (distinct CITES kinds); ordered by from, to, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(a:Document {counted: true})-[c:CITES]->(t)
OPTIONAL MATCH (p:Source)-[:PUBLISHED]->(t)
WITH s, a, c, t, min(p.key) AS publisher
WITH s.key AS from, a, c,
     CASE WHEN t:Source THEN t.key
          WHEN coalesce(t.type, '') = 'primary' THEN t.id
          ELSE publisher END AS to
WHERE to IS NOT NULL
RETURN from, to, count(DISTINCT a) AS documents, collect(DISTINCT c.kind) AS kinds
ORDER BY from, to
LIMIT $limit
