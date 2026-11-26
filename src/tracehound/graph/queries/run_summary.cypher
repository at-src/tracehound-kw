// returns: one row summarising what the run covers: documents (counted Documents), dated (those with a date), first_date and last_date (earliest and latest dates of counted Documents, null when none is dated), sources (Sources that published counted Documents), cited_sources (Sources outside the corpus that counted Documents cite), references (Documents that are not counted) and claims (Claims carried by counted Documents)
// params: none
// mode: read
OPTIONAL MATCH (d:Document {counted: true})
WITH count(d) AS documents, count(d.date) AS dated, min(d.date) AS first_date, max(d.date) AS last_date
CALL () {
  OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(:Document {counted: true})
  RETURN count(DISTINCT s) AS sources
}
CALL () {
  OPTIONAL MATCH (:Document {counted: true})-[:CITES]->(x:Source)
  WHERE NOT coalesce(x.in_corpus, false)
  RETURN count(DISTINCT x) AS cited_sources
}
CALL () {
  OPTIONAL MATCH (r:Document)
  WHERE NOT coalesce(r.counted, false)
  RETURN count(r) AS references
}
CALL () {
  OPTIONAL MATCH (c:Claim)<-[:CARRIES]-(:Document {counted: true})
  RETURN count(DISTINCT c) AS claims
}
RETURN documents, dated, first_date, last_date, sources, cited_sources, references, claims
