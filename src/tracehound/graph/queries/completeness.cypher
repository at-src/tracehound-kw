// returns: one row per in-corpus Source (the per-source completeness record): key, name, region, kind, access_status, access_note, archive_fallback, the cumulative counts listed, skipped_window, skipped_prefilter, skipped_cap, skipped_known, attempted, unreadable, extracted, not_relevant, copies, undated, estimated_dates, read_full, read_partial, read_archived and archive_missed (0 when not recorded), found (read_full + read_partial + unreadable, the base of the read shares), counted (counted Documents it published), unreadable_reasons, found_by_counts and discovery (JSON text, null when not recorded); ordered by key, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)
WHERE coalesce(s.in_corpus, false)
OPTIONAL MATCH (s)-[:PUBLISHED]->(d:Document {counted: true})
WITH s, count(d) AS counted
RETURN s.key AS key, s.name AS name, s.region AS region, s.kind AS kind,
       s.access_status AS access_status, s.access_note AS access_note,
       coalesce(s.archive_fallback, false) AS archive_fallback,
       coalesce(s.listed, 0) AS listed, coalesce(s.skipped_window, 0) AS skipped_window,
       coalesce(s.skipped_prefilter, 0) AS skipped_prefilter, coalesce(s.skipped_cap, 0) AS skipped_cap,
       coalesce(s.skipped_known, 0) AS skipped_known, coalesce(s.attempted, 0) AS attempted,
       coalesce(s.unreadable, 0) AS unreadable, coalesce(s.extracted, 0) AS extracted,
       coalesce(s.not_relevant, 0) AS not_relevant, coalesce(s.copies, 0) AS copies,
       coalesce(s.undated, 0) AS undated, coalesce(s.estimated_dates, 0) AS estimated_dates,
       coalesce(s.read_full, 0) AS read_full, coalesce(s.read_partial, 0) AS read_partial,
       coalesce(s.read_archived, 0) AS read_archived, coalesce(s.archive_missed, 0) AS archive_missed,
       coalesce(s.read_full, 0) + coalesce(s.read_partial, 0) + coalesce(s.unreadable, 0) AS found,
       counted,
       s.unreadable_reasons AS unreadable_reasons, s.found_by_counts AS found_by_counts,
       s.discovery AS discovery
ORDER BY key
LIMIT $limit
