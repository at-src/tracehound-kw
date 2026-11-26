// does: merges Item nodes from $rows
// params: $rows
// mode: write
UNWIND $rows AS r
MERGE (i:Item {key: r.key})
SET i.label = r.label
