// does: removes every Claim node whose key is in $keys with all its relationships (CARRIES among them), so claims merged into another claim leave the graph
// params: $keys
// mode: write
MATCH (c:Claim)
WHERE c.key IN $keys
DETACH DELETE c
