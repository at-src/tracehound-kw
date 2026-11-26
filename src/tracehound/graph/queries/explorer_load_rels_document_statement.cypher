// does: creates one relationship per graph.json relationship row from the Document with id r.from_key to the Statement with key r.to_key, of type r.type with properties r.properties, in an empty in-memory store; rows whose end nodes are missing are skipped; used by the browser explorer and its tests, run once per empty store
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (a:Document {id: r.from_key})
MATCH (b:Statement {key: r.to_key})
CREATE (a)-[x:$(r.type)]->(b)
SET x = r.properties
