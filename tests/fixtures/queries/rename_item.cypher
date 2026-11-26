// returns: one row: the renamed Item's key
// params: $key, $label
// mode: write
MATCH (i:Item {key: $key})
SET i.label = $label
RETURN i.key AS key
