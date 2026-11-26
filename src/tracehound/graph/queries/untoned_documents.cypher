// returns: one row per counted Document with no tone yet, ordered by id: id, headline and summary (the clipped summary held in the graph)
// params: none
// mode: read
MATCH (d:Document)
WHERE d.counted = true AND d.tone IS NULL
RETURN d.id AS id, d.headline AS headline, d.summary AS summary
ORDER BY id
