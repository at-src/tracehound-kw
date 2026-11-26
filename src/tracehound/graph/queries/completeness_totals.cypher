// returns: one row over the in-corpus Sources: sources (the base of blocked_sources), blocked_sources (those whose access status is blocked, or with unreadable pages and nothing read), found (read_full + read_partial + unreadable, the base of the read shares), read_full, read_partial, read_archived and unreadable
// params: none
// mode: read
OPTIONAL MATCH (s:Source)
WHERE coalesce(s.in_corpus, false)
WITH s, coalesce(s.read_full, 0) AS full, coalesce(s.read_partial, 0) AS part, coalesce(s.unreadable, 0) AS bad
RETURN count(s) AS sources,
       sum(CASE WHEN s IS NOT NULL AND (s.access_status = 'blocked' OR (bad > 0 AND full + part = 0))
                THEN 1 ELSE 0 END) AS blocked_sources,
       sum(CASE WHEN s IS NULL THEN 0 ELSE full + part + bad END) AS found,
       sum(CASE WHEN s IS NULL THEN 0 ELSE full END) AS read_full,
       sum(CASE WHEN s IS NULL THEN 0 ELSE part END) AS read_partial,
       sum(coalesce(s.read_archived, 0)) AS read_archived,
       sum(CASE WHEN s IS NULL THEN 0 ELSE bad END) AS unreadable
