// returns: one row per Claim and Statement: claim (key), claim_label, statement (key), statement_label, date, base (distinct counted Documents carrying the claim dated on or after the statement date), mentioning (those with a MENTIONS relationship to the statement), by_link (via link or link_and_phrase) and by_phrase (via phrase or link_and_phrase), rows with base 0 left out; ordered by claim and statement, at most $limit rows
// params: $limit
// mode: read
MATCH (c:Claim)
MATCH (st:Statement)
OPTIONAL MATCH (c)<-[:CARRIES]-(d:Document {counted: true})
OPTIONAL MATCH (d)-[m:MENTIONS]->(st)
WITH c, st, d, m, (d.date IS NOT NULL AND d.date >= st.date) AS later
WITH c, st,
     count(DISTINCT CASE WHEN later THEN d.id END) AS base,
     count(DISTINCT CASE WHEN later AND m IS NOT NULL THEN d.id END) AS mentioning,
     count(DISTINCT CASE WHEN later AND m.via IN ['link', 'link_and_phrase'] THEN d.id END) AS by_link,
     count(DISTINCT CASE WHEN later AND m.via IN ['phrase', 'link_and_phrase'] THEN d.id END) AS by_phrase
WHERE base > 0
RETURN c.key AS claim, c.label AS claim_label, st.key AS statement, st.label AS statement_label,
       st.date AS date, base, mentioning, by_link, by_phrase
ORDER BY claim, statement
LIMIT $limit
