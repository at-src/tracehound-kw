// returns: one row per outgoing CITES relationship of Document $id: to_label (Document or Source), to_id (document id or source key), kind, resolution, evidence, count, sentence_indexes and later, ordered by to_label, to_id and kind, at most $limit rows
// params: $id, $limit
// mode: read
MATCH (d:Document {id: $id})-[c:CITES]->(t)
WITH c, t, CASE WHEN t:Document THEN 'Document' ELSE 'Source' END AS to_label
RETURN to_label, CASE WHEN to_label = 'Document' THEN t.id ELSE t.key END AS to_id, c.kind AS kind,
       c.resolution AS resolution, c.evidence AS evidence, c.count AS count,
       c.sentence_indexes AS sentence_indexes, c.later AS later
ORDER BY to_label, to_id, kind
LIMIT $limit
