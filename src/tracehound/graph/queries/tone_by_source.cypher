// returns: one row per Source with counted Documents: source, name, documents, rated (documents with a tone, the base of the tone figures), median_tone (lower median of rated tones, null when none rated), negative, neutral and positive (rated documents with tone below, at or above zero); ordered by source, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
RETURN s.key AS source, s.name AS name,
       count(d) AS documents,
       count(d.tone) AS rated,
       percentileDisc(d.tone, 0.5) AS median_tone,
       sum(CASE WHEN d.tone < 0 THEN 1 ELSE 0 END) AS negative,
       sum(CASE WHEN d.tone = 0 THEN 1 ELSE 0 END) AS neutral,
       sum(CASE WHEN d.tone > 0 THEN 1 ELSE 0 END) AS positive
ORDER BY source
LIMIT $limit
