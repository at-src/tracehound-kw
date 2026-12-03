// does: sets purpose, influential, contexts and purpose_from = "semantic_scholar" on the reference CITES relationship from Document r.from_id to Document r.to_id, one row each; rows without such a relationship are skipped, and writing the same rows again leaves the graph unchanged
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (a:Document {id: r.from_id})-[c:CITES]->(b:Document {id: r.to_id})
WHERE c.kind = "reference"
SET c.purpose = r.purpose,
    c.influential = r.influential,
    c.contexts = r.contexts,
    c.purpose_from = "semantic_scholar"
