// does: removes every outgoing CITES relationship of the Documents whose ids are in $ids, so cite can write them again
// params: $ids
// mode: write
MATCH (d:Document)-[c:CITES]->()
WHERE d.id IN $ids
DELETE c
