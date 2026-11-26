// returns: one row with resolved (credited sentences on CITES credits resolved to a Document through a shared claim) and unresolved (credited sentences still on CITES credits to a Source), over counted Documents
// params: none
// mode: read
MATCH (d:Document {counted: true})-[c:CITES]->(x)
WHERE c.kind IN ['credit', 'first_credit']
RETURN coalesce(sum(CASE WHEN c.resolution = 'claim_date' THEN size(c.sentence_indexes) ELSE 0 END), 0) AS resolved,
       coalesce(sum(CASE WHEN c.resolution = 'claim_date' THEN 0 ELSE size(c.sentence_indexes) END), 0) AS unresolved
