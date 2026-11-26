// returns: one row per Claim, Statement and Source publishing a counted Document that carries the claim: claim (key), claim_label, statement (key), statement_label, source (key), source_name, base (distinct such Documents dated on or after the statement date), mentioning (those with a MENTIONS relationship to the statement), by_link (via link or link_and_phrase) and by_phrase (via phrase or link_and_phrase), rows with base 0 left out; ordered by claim, statement and source, at most $limit rows
// params: $limit
// mode: read
MATCH (c:Claim)<-[:CARRIES]-(d:Document {counted: true})<-[:PUBLISHED]-(s:Source)
MATCH (st:Statement)
OPTIONAL MATCH (d)-[m:MENTIONS]->(st)
WITH c, st, s, d, m, (d.date IS NOT NULL AND d.date >= st.date) AS later
WITH c, st, s,
     count(DISTINCT CASE WHEN later THEN d.id END) AS base,
     count(DISTINCT CASE WHEN later AND m IS NOT NULL THEN d.id END) AS mentioning,
     count(DISTINCT CASE WHEN later AND m.via IN ['link', 'link_and_phrase'] THEN d.id END) AS by_link,
     count(DISTINCT CASE WHEN later AND m.via IN ['phrase', 'link_and_phrase'] THEN d.id END) AS by_phrase
WHERE base > 0
RETURN c.key AS claim, c.label AS claim_label, st.key AS statement, st.label AS statement_label,
       s.key AS source, s.name AS source_name,
       base, mentioning, by_link, by_phrase
ORDER BY claim, statement, source
LIMIT $limit
