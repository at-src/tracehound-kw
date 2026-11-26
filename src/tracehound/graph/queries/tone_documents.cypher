// returns: one row per counted Document, ordered by id: id, headline and summary (the summary as extracted)
// params: none
// mode: read
MATCH (d:Document)
WHERE d.counted = true
RETURN d.id AS id, d.headline AS headline, d.summary AS summary
ORDER BY id
