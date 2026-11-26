// does: creates one node per graph.json node row, with label r.label and properties r.properties, in an empty in-memory store; used by the browser explorer and its tests, run once per empty store (the explorer resets the store before loading)
// params: $rows
// mode: write
UNWIND $rows AS r
CREATE (n:$(r.label))
SET n = r.properties
