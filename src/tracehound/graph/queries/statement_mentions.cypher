// returns: one row per Statement: statement (key), label, date, base (distinct counted Documents carrying any Claim dated on or after the statement date), mentioning (those with a MENTIONS relationship to the statement), by_link (via link or link_and_phrase) and by_phrase (via phrase or link_and_phrase); ordered by date, then statement, at most $limit rows
// params: $limit
// mode: read
MATCH (st:Statement)
CALL (st) {
  OPTIONAL MATCH (d:Document {counted: true})-[:CARRIES]->(:Claim)
  WHERE d.date IS NOT NULL AND d.date >= st.date
  OPTIONAL MATCH (d)-[m:MENTIONS]->(st)
  RETURN count(DISTINCT d.id) AS base,
         count(DISTINCT CASE WHEN m IS NOT NULL THEN d.id END) AS mentioning,
         count(DISTINCT CASE WHEN m.via IN ['link', 'link_and_phrase'] THEN d.id END) AS by_link,
         count(DISTINCT CASE WHEN m.via IN ['phrase', 'link_and_phrase'] THEN d.id END) AS by_phrase
}
RETURN st.key AS statement, st.label AS label, st.date AS date, base, mentioning, by_link, by_phrase
ORDER BY date, statement
LIMIT $limit
