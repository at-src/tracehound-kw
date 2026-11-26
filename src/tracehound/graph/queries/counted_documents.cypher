// returns: one row per counted Document: id, date and published_at, ordered by id, for finding claim sentences
// params: none
// mode: read
MATCH (d:Document {counted: true})
RETURN d.id AS id, d.date AS date, d.published_at AS published_at
ORDER BY id
