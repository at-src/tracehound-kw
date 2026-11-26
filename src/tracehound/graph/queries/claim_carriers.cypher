// returns: one row per CARRIES relationship: doc_id, claim (key), label, sentence_indexes, quotes and how, ordered by doc_id and claim
// params: none
// mode: read
MATCH (d:Document)-[k:CARRIES]->(c:Claim)
RETURN d.id AS doc_id, c.key AS claim, c.label AS label, k.sentence_indexes AS sentence_indexes,
       k.quotes AS quotes, k.how AS how
ORDER BY doc_id, claim
