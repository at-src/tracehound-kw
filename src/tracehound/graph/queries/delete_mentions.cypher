// does: removes every MENTIONS relationship, so resolve can write them again
// params: none
// mode: write
MATCH (:Document)-[m:MENTIONS]->(:Statement)
DELETE m
