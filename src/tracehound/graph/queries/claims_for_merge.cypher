// returns: one row per Claim: key, label and documents (distinct counted Documents carrying it), ordered by key
// params: none
// mode: read
MATCH (c:Claim)
OPTIONAL MATCH (c)<-[:CARRIES]-(d:Document {counted: true})
RETURN c.key AS key, c.label AS label, count(DISTINCT d) AS documents
ORDER BY key
