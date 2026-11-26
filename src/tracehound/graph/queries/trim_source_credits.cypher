// does: keeps only the sentence indexes r.remaining (and their count) on the CITES credit of kind r.kind from Document r.from_id to Source r.credited_source, and removes that relationship when none remain
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (d:Document {id: r.from_id})-[old:CITES {kind: r.kind}]->(:Source {key: r.credited_source})
SET old.sentence_indexes = r.remaining,
    old.count = size(r.remaining)
WITH old
WHERE size(old.sentence_indexes) = 0
DELETE old
