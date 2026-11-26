// does: removes every Statement node whose key is not in $keys, with its MENTIONS relationships, so the graph holds only the configured statements
// params: $keys
// mode: write
MATCH (st:Statement)
WHERE NOT st.key IN $keys
OPTIONAL MATCH (:Document)-[m:MENTIONS]->(st)
DELETE m, st
