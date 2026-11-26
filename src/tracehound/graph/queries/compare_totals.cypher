// returns: one row for run comparison: adapter, subject, window_start, window_end, event_date, tracehound_version, tone_prompt_sha256 and lexicon_sha256 from the latest Run node, documents (counted Documents, the base of the shares), read_full (counted Documents with full text), estimated (counted Documents with an estimated date) and sources (Sources that published counted Documents)
// params: none
// mode: read
MATCH (r:Run)
WITH r ORDER BY r.generation DESC, r.id DESC LIMIT 1
OPTIONAL MATCH (d:Document {counted: true})
WITH r, count(d) AS documents,
     sum(CASE WHEN d.text_status = 'full' THEN 1 ELSE 0 END) AS read_full,
     sum(CASE WHEN coalesce(d.date_estimated, false) THEN 1 ELSE 0 END) AS estimated
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(:Document {counted: true})
RETURN r.adapter AS adapter, r.subject AS subject, r.window_start AS window_start, r.window_end AS window_end,
       r.event_date AS event_date, r.tracehound_version AS tracehound_version,
       r.tone_prompt_sha256 AS tone_prompt_sha256, r.lexicon_sha256 AS lexicon_sha256,
       documents, read_full, estimated, count(DISTINCT s) AS sources
