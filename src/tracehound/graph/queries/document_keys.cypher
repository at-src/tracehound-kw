// returns: one row per Document: id, canonical_url, copy_urls (empty list when none), status and reason, ordered by id, for update
// params: none
// mode: read
MATCH (d:Document)
RETURN d.id AS id, d.canonical_url AS canonical_url, coalesce(d.copy_urls, []) AS copy_urls,
       d.status AS status, d.reason AS reason
ORDER BY id
