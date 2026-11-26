// returns: one row per Document: id, canonical_url, copy_urls (empty list when none), external_ids (empty list when none), date and status, ordered by id, for resolving citations
// params: none
// mode: read
MATCH (d:Document)
RETURN d.id AS id, d.canonical_url AS canonical_url, coalesce(d.copy_urls, []) AS copy_urls,
       coalesce(d.external_ids, []) AS external_ids, d.date AS date, d.status AS status
ORDER BY id
