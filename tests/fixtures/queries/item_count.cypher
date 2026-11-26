// returns: one row: the number of Item nodes as n
// params: none
// mode: read
MATCH (i:Item)
RETURN count(i) AS n
