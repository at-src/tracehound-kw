// does: merges the Run node $id for one generation and sets every property in the map $props; a null value removes that property; returns id and generation
// params: $id, $props
// mode: write
MERGE (r:Run {id: $id})
SET r += $props
RETURN r.id AS id, r.generation AS generation
