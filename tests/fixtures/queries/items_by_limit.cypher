// returns: one row per Item: key, ordered by key
// params: $limit
// mode: read
MATCH (i:Item)
RETURN i.key AS key
ORDER BY key
LIMIT $limit
